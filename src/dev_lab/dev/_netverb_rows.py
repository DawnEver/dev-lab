"""The classification table: which failures of a network verb can clear on a retry, and which cannot.

DATA, AND NOTHING ELSE. The machinery that reads it is :mod:`dev_lab.dev.netverb`; the seam is
the one `_rule_rows.py`/`rules.py` already draws, and for the same measured reason -- a table edited
through the module that checks it drifts, because the edit that adds a row can relax the check that
would have refused it and the diff looks like one change.

WHY A TABLE AT ALL, rather than "retry three times and see". Retrying a REFUSAL is the cost the rule
is named for: an hour of CPU spent to be told the identical thing. Retrying a TRANSIENT is the whole
point of the wrapper. Only evidence separates them, so every row below carries the incident it was
read off, and a shape nobody has measured gets no row -- it falls through to the default, which is
stated in the machinery.

THE PATTERNS ARE MATCHED CASE-INSENSITIVELY AS SUBSTRINGS of the attempt's WHOLE combined output
(stdout and stderr together). Both halves are needed and that is measured, not defensive: a pre-push
hook writes its refusal to STDOUT while git's own failure goes to stderr, so a classifier reading
stderr alone was blind to exactly the line it had been taught to recognize.
"""

from __future__ import annotations

from typing import Final

from dev_lab.dev.indexlock import DOOR, LANE_DOOR

#: ``(diagnosis, retryable, patterns)`` -- the diagnosis spelling matches
#: :class:`dev_lab.dev.netverb.Diagnosis`'s values, which is the only coupling between the two
#: halves. Order matters: the FIRST row whose pattern is present wins, so the permanent rows are
#: written above the transient ones -- a push that is rejected also prints "failed to push some
#: refs", and reading that first would turn a refusal into three refusals.
ROWS: Final[tuple[tuple[str, bool, tuple[str, ...]], ...]] = (
    (
        # AN INSTALLER COULD NOT REPLACE A FILE A RUNNING PROCESS HOLDS. Measured 2026-11-20: `winget install
        # astral-sh.uv --version X --force` failed 3/3 as unclassified with `remove: Access is denied` on
        # `WinGet/Packages/astral-sh.uv_.../uv.exe` -- running uv processes held it. Windows refuses to delete
        # a running exe but allows renaming it, so the cure is moving it aside, never waiting and retrying.
        'file-held',
        False,
        ('remove: access is denied',),
    ),
    (
        # uv REFUSED TO UPDATE ITSELF: it was not installed by its standalone scripts. Measured 2026-11-21: `uv.EXE
        # self update 0.13.9` on a Python install's `Scripts/uv.EXE` gave up 3/3 as unclassified; uv's answer is
        # about how it was installed, which no attempt changes.
        'self-update-refused',
        False,
        ('self-update is only available for uv binaries installed via the standalone installation scripts',),
    ),
    (
        # GIT'S OWN PROTOCOL POLICY REFUSED A LOCAL TRANSPORT. Measured 2026-10-19 downstream: `dep
        # --bootstrap <worktree>` ran `git submodule update --init --recursive`, whose submodule URL is a
        # LOCAL path (the main checkout's `.git/modules/...`), and git refused it as `transport 'file' not
        # allowed` (protocol.file.allow defaults to `user` since 2.38.1). Retried three times as
        # unclassified; the answer is a config value, so no attempt can change it.
        'transport-refused',
        False,
        ("transport 'file' not allowed",),
    ),
    (
        # NO INTERPRETER FITS THE PROJECT'S requires-python. Measured 2026-11-26: `dep --bootstrap` with a misfit
        # Python gave up 3/3 as unclassified ("looks transient") and never named the interpreter to use; uv's
        # answer is about the host's interpreters, which no attempt changes. Above the hook row: a hook may print it.
        'python-unfit',
        False,
        ('no interpreter found for python', "incompatible with the project's python requirement"),
    ),
    (
        # THE PROJECT HAS NO LOCK. Measured 2026-11-26: `dep --bootstrap` of a config-only repo (no uv.lock) was
        # retried 3/3 as "transient"; a frozen sync of a lock that does not exist fails the same way every time.
        'lock-absent',
        False,
        ('unable to find lockfile',),
    ),
    (
        # A FULL VOLUME. Measured 2026-12-04 downstream: `dep --sync` died with `sqlite3.
        # OperationalError: database or disk is full` and `[Errno 28] No space left on device` while C: showed 232 GB
        # free, and was retried 3/3 as unclassified. SQLITE_FULL is raised for the database's volume OR SQLite's
        # temp volume (TEMP, TMP on Windows); a retry writes into the same full disk, so only freeing it clears it.
        'disk-full',
        False,
        ('database or disk is full', 'no space left on device', 'not enough space on the disk'),
    ),
    (
        # A GIT HOOK THAT CANNOT START. Measured 2026-11-26: a push failed on a retired pre-commit framework shim
        # (`No module named pre_commit`) and netverb called it transient 3/3; the hook file names a module its
        # interpreter lacks, so only reinstalling the hooks changes the answer.
        'hook-unrunnable',
        False,
        ('no module named pre_commit', "no module named 'pre_commit'"),
    ),
    (
        # A RATE LIMIT, ABOVE THE 403 ROW BECAUSE IT IS ANSWERED AS A 403. Measured 2026-11-05: GitHub's
        # `403 API rate limit exceeded` read as a refused credential and was never retried. The limit
        # resets on its own clock, so an attempt after the wait clears it; the forge door reads that
        # wait off `Retry-After` / `X-RateLimit-Reset` (`forgefailure.pause`). ABOVE THE HOOK ROW too
        # (2026-12-07): NO-PUSH-ONTO-A-CLOSED-PR refused a push because the forge answered this limit and the
        # push was called remote-absent ("retrying cannot help"); the limit clears at its reset whoever reports it.
        'rate-limited',
        True,
        ('rate limit exceeded', 'secondary rate limit', 'too many requests', 'error: 429', 'http 429'),
    ),
    (
        # A PRE-PUSH HOOK'S REFUSAL. Measured 2026-09-17 in this session: a repo's pre-push hook
        # refused a push and printed the identical refusal on all three attempts -- the same tree
        # re-judged by the same hook returns the same answer, and each re-judgment paid the hook's
        # full cost. The hook is LOCAL, so no backoff and no forge can change its mind.
        'hook-refused',
        False,
        # `[githooks] pre-push: N hook(s) failed` is this family's own runner (2026-10-13: a
        # session-branch refusal read as unclassified and was retried three times); a hook
        # run bare still prints its own indented `  REFUSED: <RULE-ID>` line.
        (
            'pre-push hook',
            'pre-receive hook declined',
            'hook declined',
            'hooks/pre-push',
            '[githooks] pre-push:',
            '  refused: ',
        ),
    ),
    (
        # THE REF ITSELF IS STALE OR PROTECTED -- git's own vocabulary for "your input is wrong".
        # Inherited from consumer-a's `with-retry.sh`, whose own comment records that its
        # `[rejected]` row could not fire while the classifier read only the first line, so a
        # rejected ref burned all three attempts the check existed to skip.
        'ref-rejected',
        False,
        ('[rejected]', 'non-fast-forward', 'fetch first', 'updates were rejected'),
    ),
    (
        # THE BRANCH AND ITS UPSTREAM DIVERGED: a fast-forward cannot move it. Measured 2026-12-03 (consumer #1921):
        # `git pull --ff-only` 2 ahead and 4 behind was 'unclassified' and retried 3 times to the same answer.
        'diverged',
        False,
        ('not possible to fast-forward', "diverging branches can't be fast-forwarded", 'have diverged'),
    ),
    (
        # THE COMMAND WAS SPELLED WRONG. Measured 2026-11-26: deterministic refusals were
        # retried 3x as "transient"; an argument parser answers the same argv identically every time.
        'usage-refused',
        False,
        (
            'error: unexpected argument',
            'error: unrecognized arguments',
            'error: unrecognized subcommand',
            'is not a git command',
            'error: unknown option',
            'error: unknown switch',
        ),
    ),
    (
        # THE RESOLVER PROVED NO SOLUTION, or no artifact fits this platform. Measured 2026-11-26 (v1 #1): a missing-
        # wheel resolution was retried 3x; the index answered, and it answers the same until the requirement moves.
        'resolution-failed',
        False,
        (
            'no solution found when resolving',
            "doesn't have a source distribution or wheel",
            'no matching distribution found',
        ),
    ),
    (
        # RUSTUP HAS NO TOOLCHAIN TO RUN. Measured 2026-11-30 (a consumer): a fresh-worktree `dep --bootstrap` failed in
        # maturin's `cargo metadata` on every attempt -- rustup had `stable` installed and no default in a non-login
        # process, and the repo declared no rust-toolchain.toml. Above the build row: uv reports it as a failed
        # build, whose remedy ("fix the error") names no door.
        'toolchain-unchosen',
        False,
        ('no default is configured', 'no default toolchain is configured', 'no default toolchain configured'),
    ),
    (
        # RUST DID NOT COMPILE. Measured 2026-12-04 (v1 #2397): a boxed native `dep --sync` stopped three times at the
        # same rustc E0063 and was retried as unclassified. Above the build row, whose `failed to build` uv prints
        # around it: the source is the cause, so the remedy names the first error and the code's door.
        'compile-failed',
        False,
        ('error[e', 'could not compile `'),
    ),
    (
        # A BUILD STEP FAILED -- a compiler error, a build backend that exited non-zero. Measured 2026-11-26 (v1 #1):
        # a C compile error was retried 3x as "transient"; the same sources compile the same way every attempt.
        'build-failed',
        False,
        ('failed to build', 'subprocess-exited-with-error', 'fatal error c'),
    ),
    (
        # THE NAMED REF DOES NOT EXIST on the remote or locally: no attempt creates it.
        'ref-absent',
        False,
        ("couldn't find remote ref", 'error: src refspec'),
    ),
    (
        # THE SERVER REFUSED THE KEY: ssh authenticated nothing, and no wait installs one.
        'permission-refused',
        False,
        ('permission denied (publickey',),
    ),
    (
        # THE FORGE REFUSED THE IDENTITY IT ALREADY RESOLVED. A 403 is an answered request: the
        # server read the credential, matched it against a protected branch or a missing scope, and
        # said no. Repeating it three seconds later asks the same question of the same policy.
        # The forge API's own 401/403 is NOT read off this row: `forgework` measures it against
        # `GET /user` first (2026-10-18, a single API 401 whose credential authenticated minutes later).
        'forge-refused',
        False,
        (
            '403 forbidden',
            'error: 403',
            'protected branch',
            'you are not allowed to push',
            'permission denied to',
            # `gh`'s spelling of a token the API does not accept (`HTTP 401: Bad credentials`): a stored
            # token, never git's expiring OAuth one, so no refresh between attempts can change it.
            'bad credentials',
        ),
    ),
    (
        # A LEFT-BEHIND INDEX LOCK (v1 #1556): git refuses `Unable to create '<dir>/index.lock': File exists`. A live
        # git finishes and a later attempt lands; one a killed hook left behind only clears through its own door.
        # Ahead of the ref race: a branch deletion says `cannot lock ref` and this in one message.
        'index-lock',
        True,
        ("index.lock': file exists", "packed-refs.lock': file exists"),
    ),
    (
        # ANOTHER LOCAL PROCESS MOVED THE REF MID-UPDATE. Measured 2026-12-03 (v1 #705): several seats on one box
        # fetched the one task-ledger clone at once; git refused `cannot lock ref 'refs/remotes/origin/main': is at X
        # but expected Y` -- its LOCAL ref transaction saw a sibling's write -- and the run gave up 3/3 as
        # 'unclassified', "looks transient". The sibling finishes, so a later attempt lands: retryable.
        # The FETCH_HEAD half of the same race (v1 #2117): concurrent fetches left several for-merge lines and a `git
        # pull` refused `Cannot fast-forward to multiple branches`; merging the ref (never FETCH_HEAD) does not race.
        'ref-lock-contention',
        True,
        ('cannot lock ref', 'unable to update local ref', 'cannot fast-forward to multiple branches'),
    ),
    (
        # THE FORGE SHOWS NO REPOSITORY THERE TO THIS CREDENTIAL. A forge answers a private repository the same 404
        # whether it is absent or the credential is stale, and git refreshes the credential between attempts: seven
        # pushes of 2026-12-30 were called remote-absent and passed minutes later. Asked again, then both are named.
        'remote-unseen',
        True,
        ("fatal: repository 'http",),
    ),
    (
        # THE REMOTE DOES NOT EXIST. No backoff creates a repository.
        'remote-absent',
        False,
        (
            'repository not found',
            'does not appear to be a git repository',
            'remote: repository does not exist',
            # git's own spelling for a path or URL with no repository behind it: `repository '<x>'
            # does not exist` (git 2.42, Linux, measured on Ada 2026-10-19) or `... not found`.
            "fatal: repository '",
            # `gh`'s spelling of a repository (or a path under it) the API does not hold.
            'http 404: not found',
        ),
    ),
    (
        # THE MEASURED TRANSIENT, and the incident the whole rule was built on. 2026-08-21: a single
        # `git fetch` failed AUTH and succeeded on the retry, and was reported "blocked". 2026-09-17,
        # this session: a push to a gitea forge failed auth and succeeded on a later attempt while a
        # `fetch` cleared an identical HTTP 401 on its second attempt. A 401 is NOT a 403 -- the
        # attempt-1 auth failure is an EXPIRED OAuth access token (Git Credential Manager, username
        # OAUTH_USER): git rejects it on the 401 and the retry's fill refreshes it (measured 2026-10-21;
        # see the credentials section of the forge dev doc). An attempt later clears it: git refreshes in between.
        'transient',
        True,
        (
            'authentication failed',
            # uv's spelling, measured 2026-10-19 (a downstream `dep --sync`): one `uv sync` of a git
            # dependency failed with it, and the next run passed on its first attempt.
            'failed to authenticate',
            'error: 401',
            '401 unauthorized',
            'could not read username',
            'could not read password',
            'terminal prompts disabled',
            'could not resolve host',
            'could not resolve proxy',
            # git's LAST LINE over ssh whatever ended the connection: it proves no absence (each named cause is above).
            'could not read from remote repository',
            'connection reset',
            'connection timed out',
            'connection refused',
            'operation timed out',
            'unable to access',
            'the remote end hung up unexpectedly',
            'rpc failed',
            'early eof',
            'ssl_error',
            'gnutls_handshake',
            'internal server error',
            'bad gateway',
            'service unavailable',
            'gateway timeout',
        ),
    ),
)


#: What to DO about a permanent diagnosis whose answer is not in the command's own output.
REMEDIES: Final[dict[str, str]] = {
    'index-lock': (
        'git refused on an index.lock or packed-refs.lock: a stale index.lock (zero-byte '
        'or old, no live git in the worktree) is cleared '
        f"when nothing holds it by: {LANE_DOOR}; a stale packed-refs.lock is the whole repository's: {DOOR}"
    ),
    'ref-lock-contention': (
        'another process on this machine updated the same ref of this checkout at the same moment (a local race, '
        'not the network) -- serialize the writers: the task ledger publishes under its write lock through '
        '`python -m dev_lab.dev.taskpublish` (fetch, then merge the ref origin/<branch>, never FETCH_HEAD); any other '
        'checkout reruns once its sibling git command finished, merging the ref rather than pulling'
    ),
    'remote-unseen': (
        'the forge shows no repository there to the credential git used: either the URL is wrong (`git remote -v`) or '
        'the credential is stale or lacks the right -- `python -m dev_lab.dev.forge pr list` in this checkout answers '
        'when the repository is there; then run this command again'
    ),
    'transport-refused': (
        'a LOCAL-path remote (a submodule cloned from a checkout .git/modules directory) needs '
        '`git -c protocol.file.allow=always ...` on that one command -- '
        'dev_lab.dev._dep_network.init_submodules passes it'
    ),
    'file-held': (
        'a running process holds a file the installer must replace -- move the held file aside (renaming a '
        'running exe is allowed) and install again; dev_lab.dev.uvfollow does this for uv'
    ),
    'self-update-refused': (
        'this uv was installed by pip or a package manager, so move it through that installer (`<its python> -m '
        'pip install uv==<version>`); a lock never needs it moved -- dev_lab.dev.uvrelease installs the pinned '
        'release beside it as the lock writer'
    ),
    'python-unfit': (
        'no interpreter this command found fits the project requires-python -- name one that does with '
        '`uv python find "<requires-python>"` (`uv python install "<requires-python>"` fetches one), then rerun '
        'with it: `<that python> -m dev_lab.dev.dep --bootstrap <tree>`'
    ),
    'lock-absent': (
        'the project has no uv.lock, so there is nothing to build -- a repo with no Python environment (config '
        'only) needs no bootstrap; a Python project locks first (`uv lock`) and commits uv.lock'
    ),
    'disk-full': (
        "a volume this command writes is full: the file's own volume, or SQLite's temp volume ($env:TEMP / $TMP, "
        'often C: while the free space is on another drive), or a per-user NTFS quota (`fsutil quota query <drive>:`) '
        'that `Get-PSDrive` does not show -- measure each (`Get-PSDrive -PSProvider FileSystem`, '
        "`[IO.DriveInfo]::new('<drive>').AvailableFreeSpace`, `$env:TEMP`), and for the box ledger "
        '(state/box.sqlite under the machine home, or $LAB_COMMONS_BOX) its size, its -wal size and '
        '`PRAGMA integrity_check`; '
        'free that volume or point TEMP/TMP at one with room, then rerun -- never retry it'
    ),
    'hook-unrunnable': (
        'a git hook could not start: it imports a module its interpreter lacks (a retired pre-commit framework '
        'shim) -- reinstall the family hooks: `<venv python> -m dev_lab.dev.hook_install --install`, then retry'
    ),
    'usage-refused': 'the command line itself was refused -- fix the arguments its usage line names',
    'resolution-failed': (
        'the resolver proved the requirements unsatisfiable on this platform -- move the requirement or the pin it '
        'names (`<venv python> -m dev_lab.dev.dep --lock-upgrade <tree>`), never retry it'
    ),
    'toolchain-unchosen': (
        'rustup has toolchains and no default in this process, and nothing chose one -- declare it in the repo '
        '(`python -m dev_lab.dev.rusttoolchain render --repo <checkout>` writes the family rust-toolchain.toml; '
        'commit it), or give this host a default: `rustup default stable`'
    ),
    'compile-failed': (
        'the same source fails to compile the same way on every attempt -- fix the code; if the base itself is red, '
        'sync the repaired integration branch with `python -m dev_lab.dev.forge sync` and build that instead'
    ),
    'build-failed': 'a build step failed the same way it will fail again -- fix the error the build output names',
    'diverged': (
        'the branch and its upstream diverged, so no fast-forward moves it -- merge integration with '
        '`python -m dev_lab.dev.forge sync` (the tasks ledger: its publisher `python -m dev_lab.dev.taskpublish`)'
    ),
    'rate-limited': (
        'the forge rate limit did not reset within the attempts -- retry after the rate limit resets (the time its '
        'X-RateLimit-Reset names, quoted by the forge client as "resets at"), never in a loop before it'
    ),
    'ref-absent': 'the ref named does not exist there -- check the spelling with `git ls-remote <remote>`',
    'permission-refused': 'the server refused this credential -- fix the key or the grant it names, then retry once',
    # A forge refusal's answer is a JSON body no reader sees unless it is quoted: ForgeCallFailed appends it.
    'forge-refused': 'the forge answered and refused this call -- fix what its answer names',
}
