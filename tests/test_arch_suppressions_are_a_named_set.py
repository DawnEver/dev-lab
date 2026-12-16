"""THE SUPPRESSION RATCHET: every silenced check is a NAMED waiver carrying its reason.

A suppression is a check that was asked a question and told not to answer. That is sometimes right --
three of the entries below are unavoidable -- but it is never free, and the failure mode is that the
list only ever grows: each new one looks like the last one, nobody can tell which, and the checks
this repo advertises quietly stop covering the code it ships to four other repos.

THE PIN IS A NAMED SET, NOT A COUNT, and that is the point of the whole module. An integer pin cannot
say WHICH row moved -- a suppression removed and a suppression added net to the same digit -- so the
honest-looking repair when it disagrees is to edit the number, which is how a pin ends up documenting
whatever the tree happens to contain. A named set forces the edit to say what changed.

THE RATCHET HAS TWO SIDES. An undeclared suppression reds, and a declared suppression that has
DISAPPEARED reds too. Without the second half nothing ever comes off the list, and a waiver nothing
uses is exactly as wrong as an undeclared one: it asserts a constraint on code that no longer exists.

THE ANCHOR IS THE SUPPRESSED SOURCE TEXT, NOT A LINE NUMBER. A line number churns on every unrelated
edit above it, and a pin that reds for an unrelated reason is a pin that gets deleted. The code on
the line -- comment stripped -- does not move when something above it does, it distinguishes two
suppressions of the SAME rule inside one function, and it
lets a reader of the pin see what is being waived without opening the file.

THE REASON LIVES IN THE DECLARATION, not on the source line. Two reasons for that call: a per-file
``ruff`` ignore in ``pyproject.toml`` has no source line to carry a comment, so only the declaration
can hold every waiver's reason in one shape; and a trailing comment is prose no tool consults, while
the dict value below is refused when it is empty. A source-line comment stays welcome -- it is just
not the thing under guard.

SCOPE is ``src/`` and ``tests/`` -- the two corpora every sibling guard uses, and this repo has no
``scripts/`` tree -- plus ``pyproject.toml``, where a suppression can hide without appearing in any
Python file at all.
"""

from __future__ import annotations

import io
import re
import tokenize
import tomllib
from pathlib import Path
from typing import Final

from _arch_corpus import ROOT, SOURCE_FLOOR, TEST_FLOOR, assert_floor, corpus_key, source_modules, suite_modules

from dev_lab.dev.failprint import subject_lines, subjects_of

#: A suppression site: ``(repo-relative path, rule code, anchor)``. The anchor is the suppressed
#: source text with the comment stripped, or -- for a whole-line comment and for a ``pyproject.toml``
#: per-file ignore -- the comment text and the file glob respectively.
Site = tuple[str, str, str]

#: EVERY suppression this repo allows, each with the reason it is allowed to exist.
#: RE-MEASURED 2026-09-17, when this repo adopted the family's 58-selector `select`: 62 sites, of
#: which 10 are the ``tests/**`` per-file ignores in ``pyproject.toml``. It was 14 the day before,
#: and the jump is the cost of the adoption rather than a loosening: 50 selector groups that had
#: never been asked anything here started asking, and every site below names which rule it silences,
#: on what source line, and why that one is allowed.
#:
#: THE PREVIOUS MEASUREMENT, KEPT: 2026-09-16 read 8 sites across 5 modules under ``src/``, 6 across
#: 4 modules under ``tests/`` (three source lines, two of which silence two rules each), and 0
#: per-file ignores in ``pyproject.toml``.
#:
#: THE ``src/`` COUNT ALREADY SAID 5 MODULES WHILE THE TABLE HELD 4, and that is worth a line here.
#: ``3cce383`` added a marker in ``docsite.py`` and one in ``test_dev_githooks.py`` and declared
#: neither, so this guard had been red since -- found on 2026-09-16 by a verify for an unrelated fix.
#: The COUNT was right and the TABLE was wrong, the direction this file's own docstring warns about,
#: so both rows are declared below rather than any number being edited down to meet the tree.
#: The reason shared by testcost's deferred imports.
_PLUGIN_DEFERRED: Final = (
    'testcost is a pytest plugin every session of four repos loads; its ledger, forge and machine-file readers '
    'import only when a budget plans or the forge places a part'
)
#: The reason shared by the budget-check tests' test double.
_CLAIMPASS_DOUBLE: Final = (
    'a SimpleNamespace stands in for the ClaimPass the budget check reads (repo, part_costs, test_budget, budgets, '
    'starved): a test double, not a subclass the type checker sees'
)

_LAUNCH_KEYWORDS: Final = (
    'a launcher pass-through: the keywords go on to lab_commons.launch.run/subprocess.run, whose own keywords are '
    '**kwargs: Any (outlive: bool and the typed subprocess overloads); a narrower type is 61 pyright errors, measured '
    '2026-12-02 (07736c1d)'
)

ALLOWED: Final[dict[Site, str]] = {
    (
        'tests/_ir_fixture_repo.py',
        'E501',
        '# ruff: noqa: E501 -- the embedded files are byte-for-byte inputs; their lines keep their own length.',
    ): 'the fake IR repo the tests write out is embedded byte-for-byte: wrapping a line would change the input',
    (
        'tests/_ownerdag_v1.py',
        'E501',
        '# ruff: noqa: E501 -- the embedded files are byte-for-byte inputs; their lines keep their own length.',
    ): 'the ownerdag v1 draft the tests read is embedded byte-for-byte: wrapping a line would change the input',
    (
        'tests/_forge_state.py',
        'PLR0911',
        'def _shape(self, route: str) -> tuple[str, str]:',
    ): "the fake forge's router: one return per Gitea route family, a table the forge's own URL shapes dictate",
    (
        'tests/test_dev_forgereview_bundle.py',
        'ANN401',
        'def call(self, method: str, path: str, body: dict[str, Any] | None = None, durable: object = None) -> Any:',
    ): "the fake overrides Client.call, whose answer is the endpoint's parsed JSON: its shape is the route",
    (
        'tests/test_dev_forgereview_bundle.py',
        'ANN401',
        'def _get(self, path: str) -> Any:',
    ): "the fake's GET router returns each endpoint's parsed JSON, whose shape is the route",
    (
        'tests/test_dev_failprint.py',
        'arg-type',
        'return lambda ref: fingerprints_at(_Forge(subjects), ref)',
    ): 'a _Forge stands in for the Client fingerprints_at takes: a test double, not a subclass the type checker sees',
    (
        'tests/test_dev_forgereview_bundle.py',
        'arg-type',
        'return fb.judge_pending(forge, runtimes=_RUNTIMES, fetch=prepared.fetch, run=run), seen',
    ): 'a FakeForge stands in for the Client the judge takes: a test double, not a subclass the type checker can see',
    (
        'tests/test_dev_forgereview_bundle.py',
        'arg-type',
        "assert review_tick(tmp_path, object(), review, base='main', host='h') == ()",
    ): 'PLANTED CONTROL: a bare object() as the client proves a judge base returns before any forge call',
    (
        'tests/test_dev_forgetick.py',
        'FBT001',
        'claimed: bool,',
    ): 'a parametrized case argument: pytest passes it by name, so the positional-bool hazard cannot occur',
    (
        'src/dev_lab/dev/taskbatch.py',
        'PLC0415',
        'from dev_lab.dev import task',
    ): 'task imports taskbatch at module scope for its batch verbs, so a module-scope import back is a cycle '
    'that fails at import time; the door is resolved where one batch item runs',
    (
        'src/dev_lab/dev/forgerequest.py',
        'PLC0415',
        'from dev_lab.dev.forgeunit import unit_request',
    ): 'forgeunit publishes a Job THROUGH this module (forgepublish -> forgerequest), so a module-scope '
    'import here is a cycle that fails at import time. The built-in unit producer is resolved where '
    'it is called, once per request read',
    (
        'src/dev_lab/dev/reviewcode.py',
        'ANN401',
        'def call(method: str, url: str, body: dict[str, Any] | None) -> Any:',
    ): 'the forge door returns the parsed JSON answer, whose shape is the endpoint',
    (
        'src/dev_lab/dev/reviewcode.py',
        'BLE001',
        'except Exception as failed:',
    ): 'the pre-clone settle never fails the job: any fact it cannot read means the full review runs',
    (
        'src/dev_lab/dev/reviewcode.py',
        'S310',
        'request = urllib.request.Request(url, data=data, method=method)',
    ): 'the URL is the FORGE_URL the job declares API, an https endpoint the workflow declares, never user input',
    (
        'src/dev_lab/ops/giteaadmin.py',
        'S310',
        'request = urllib.request.Request(url, data=data, headers=headers, method=method)',
    ): "the host's own Gitea API, [ops.forge] api, a boundary key only an ops.config consent changes",
    (
        'src/dev_lab/ops/giteaadmin.py',
        'S310',
        'with urllib.request.urlopen(request, timeout=30) as answer:',
    ): 'opens only the request built above to [ops.forge] api',
    (
        'src/dev_lab/dev/forgememo.py',
        'ANN401',
        'def read(self, key: tuple[str, str], attempt: Callable[[], Any]) -> Any:',
    ): "the memo hands back the forge read's parsed JSON unchanged, whose shape is the route it remembers",
    (
        'src/dev_lab/dev/family/__init__.py',
        'ANN401',
        'def declared_table(data: Mapping[str, Any], name: str, default: Any = None) -> Any:',
    ): 'a TOML table is untyped: the value is whatever the manifest declares, handed back unchanged',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        'def resend(self, write: Write) -> Any:',
    ): 'the outbox replay sends a journaled write through the same retry loop and returns its parsed JSON unchanged',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        'def _attempts(self, write: Write, data: bytes | None) -> Any:',
    ): 'the retry loop under every verb returns the parsed JSON answer, whose shape is the endpoint',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        'def landed(self, write: Write) -> Any:',
    ): "a create's read-back returns the listed object as the forge answered it -- the shape the create would have",
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        (
            'def upload(self, path: str, *, field: str, filename: str, content: bytes, '
            'durable: Durable | None = None) -> Any:'
        ),
    ): 'the attachment door returns the parsed JSON answer, normalized by its one caller (forgerecords.Attachment)',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        ') -> Any:',
    ): 'call and the journaling door under it (the end of their wrapped signatures) return the parsed JSON '
    'answer, whose shape is the endpoint; each verb normalizes it into a typed Issue/Comment/PullRequest',
    (
        'src/dev_lab/dev/_forgework_verbs.py',
        'ANN401',
        ') -> Any:',
    ): "the verbs' declaration of Client.call (the end of its wrapped signature) returns what call returns: the "
    'parsed JSON answer, whose shape is the endpoint',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        'def upload_raw(self, host: str, path: str, *, content: bytes, durable: Durable | None = None) -> Any:',
    ): "GitHub's release-asset upload returns the parsed JSON answer, normalized by its one caller "
    '(forgerecords.Attachment)',
    (
        'src/dev_lab/dev/docsite.py',
        'arg-type',
        'run(pdoc_argv(modules, out_dir, **options), cwd=root)',
    ): 'pdoc_argv takes `**options: object` so any caller option reaches it; run() is typed on str',
    (
        'src/dev_lab/dev/_dep_aftersync.py',
        'PLC0415',
        'from dev_lab.dev.famfiles import RENDER_COMMAND',
    ): 'every sync and bootstrap imports this module, and famfiles pulls every renderer (4 s, measured '
    '2026-12-01); only a relock re-renders, so the render door is read where the relock runs',
    (
        'src/dev_lab/dev/forgedeadline.py',
        'SLF001',
        'emit(refusal(argv, deadline_s, sys._current_frames().get(main)), err=True, flush=True)',
    ): 'the deadline names the phase a blocked main thread is in, and the interpreter offers that stack to '
    'another thread only as sys._current_frames (documented in the sys module; no public spelling exists)',
    (
        'src/dev_lab/dev/_frozen_resolve.py',
        'PLC0415',
        'from dev_lab.dev.mergeresolution import conflicted',
    ): 'frozen imports this module on every frozen-files hook (HOOK-UNDER-FIVE-SECONDS), and mergeresolution pulls '
    'mergeaudit and the forge stack; only a mid-merge `frozen resolve` asks for the conflicted set',
    (
        'src/dev_lab/dev/indexlock.py',
        'PLC0415',
        'from dev_lab.dev import liverun',
    ): 'indexlock.remedy is on the hook path (HOOK-UNDER-FIVE-SECONDS: it imports nothing heavy); only the rare '
    '`reap --lane` door needs the liverun census, so it is imported there',
    (
        'src/dev_lab/dev/_walls_doors.py',
        'PLC0415',
        'from dev_lab.dev.diskfull import tree_refusal',
    ): 'the walls post-tool hook runs on every tool call; diskfull pulls the census and venvprune (0.45 s), so it is '
    'imported only when a worktree add, checkout or switch may have hit a full volume',
    (
        'src/dev_lab/dev/netverb.py',
        'PLC0415',
        'from dev_lab.dev.hook_install import unwired',
    ): 'netverb is imported by light doors (merge.yml runs forge and branchprune beside lab-commons only), and '
    'hook_install pulls the hook table (packaging) and the reports (tomlkit); only a push through the CLI reads it',
    (
        'src/dev_lab/dev/storage.py',
        'PLC0415',
        'from dev_lab.dev.artifactstores import ArtifactRefused, check_rclone_config',
    ): 'the forge journal and intent writers import storage.output_path, and artifactstores reaches them '
    'through the forge layer, so a module-scope import here is a cycle; render() is a rare door',
    (
        'src/dev_lab/dev/storage.py',
        'PLC0415',
        'from dev_lab.dev.toolrelease import ToolAbsent, resolve',
    ): 'every writer imports storage (the walls ledger on each Stop, inside the hook budget); only the rclone '
    'render needs the pinned-tool table, so it is read where render runs',
    (
        'src/dev_lab/dev/storage.py',
        'no-cover',
        'if found is None:',
    ): 'output always has an in-tree default (lab_commons.storage.root), so the refusal is a guard no '
    'declaration can reach; it keeps the return type a Path instead of Path | None',
    (
        'src/dev_lab/dev/forgerecords.py',
        'PLC0415',
        'from dev_lab.dev.retentionplan import load_policy as retention',
    ): 'retentionplan reaches this module through the forge layer; the [retention] budget has one reader',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount import (',
    ): 'the package imports no verb: each verb imports the package, so a top-level import would be a cycle',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount import tick, tickwall',
    ): 'the package imports no verb: tick and tickwall import the package, so a top-level import would be a cycle',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.spec import DEFAULT_TICK_WALL',
    ): 'spec imports the package (division, grantslice) and the roles table; only the tick verb needs its default',
    (
        'src/dev_lab/dev/servelock.py',
        'PLC0415',
        'import msvcrt',
    ): 'the Windows lock primitive: msvcrt exists only on Windows, so a top-level import breaks POSIX',
    (
        'src/dev_lab/dev/servelock.py',
        'PLC0415',
        'import fcntl',
    ): 'the POSIX lock primitive: fcntl exists only on POSIX, so a top-level import breaks Windows',
    (
        'src/dev_lab/ops/totp.py',
        'PLC0415',
        'import segno',
    ): 'segno is the ops extra: only the enrolling host draws a QR; a consumer reading codes never installs it',
    (
        'tests/test_dev_githooks.py',
        'PLC0415',
        'import os',
    ): 'one helper needs the AMBIENT environment; a module-level import reads a monkeypatched one',
    (
        'tests/test_dev_doorcensus.py',
        'arg-type',
        'return DoorRow(why=_WHY, **kwargs)',
    ): 'one local builder supplies the shared reason and forwards its dict[str, object] fields verbatim',
    (
        'tests/test_famtests_injectedwidth.py',
        'arg-type',
        'assert_widths_are_the_named_set(scan, **(kwargs | over))',
    ): 'one local helper builds the keyword set as dict[str, object] so a case can override any one',
    (
        'tests/test_famtests_injectedwidth.py',
        'arg-type',
        'scan = real(paths, **kwargs)',
    ): 'a monkeypatch stand-in takes the shipped call untyped and forwards it verbatim to the real one',
    (
        'tests/test_famtests_trackedscripts.py',
        'ANN003',
        'def _forgetful(paths, **kwargs):',
    ): 'the same stand-in shape: annotating it would assert a signature the patch is not claiming',
    (
        'tests/test_famtests_trackedscripts.py',
        'ANN202',
        'def _forgetful(paths, **kwargs):',
    ): 'its return is whatever the shipped scanner returns, so a written return type would be a second claim',
    (
        'tests/test_famtests_upperbounds.py',
        'ARG005',
        "lambda spec, *, ecosystem: 'everything is a bound' if spec.strip() else None,",
    ): 'the planted control is CONVICT-EVERYTHING, so ignoring `ecosystem` is the doctoring under test',
    (
        'tests/test_famtests_upperbounds.py',
        'arg-type',
        'assert_no_undeclared_upper_bound(scan, **(kwargs | over))',
    ): 'the same overridable dict[str, object] keyword set as injectedwidth, for the same reason',
    (
        'pyproject.toml',
        'ANN001',
        'tests/**',
    ): "a test's parameters are fixtures; the type is declared once ON the fixture, and ANN2xx is not waived",
    (
        'pyproject.toml',
        'ARG002',
        'tests/**',
    ): 'a fixture requested for its SIDE EFFECT is used by being requested; dropping the parameter drops the setup',
    (
        'pyproject.toml',
        'D101',
        'tests/**',
    ): 'a test class is a named grouping; the name and the methods below it are the prose',
    (
        'pyproject.toml',
        'D102',
        'tests/**',
    ): 'a test method name in this suite is already a sentence, and a docstring would restate it',
    (
        'pyproject.toml',
        'D103',
        'tests/**',
    ): 'the same for a module-level test function',
    (
        'pyproject.toml',
        'INP001',
        'tests/**',
    ): 'tests/ is rootdir-relative by design; an __init__.py here would shadow the package under test',
    (
        'pyproject.toml',
        'N802',
        'tests/**',
    ): 'this suite SHOUTS the load-bearing word in 64 test names, and lower-casing them deletes the emphasis',
    (
        'pyproject.toml',
        'PLR2004',
        'tests/**',
    ): 'the literal in an assertion IS the expected value; hoisting it to a constant hides what is asserted',
    (
        'pyproject.toml',
        'S101',
        'tests/**',
    ): 'assert is the test vocabulary; src/ carries S101 unwaived',
    (
        'pyproject.toml',
        'SLF001',
        'tests/**',
    ): 'a test that cannot read a private member cannot pin a private invariant',
    (
        'src/dev_lab/dev/forgeheadgate.py',
        'BLE001',
        'except Exception as why:',
    ): 'the serve tick gates every open PR head in turn; one head whose gate raises (git, network, a corrupt '
    'tree) is one line for that head and must not end the tick for the others',
    (
        'src/dev_lab/dev/forgemergeready.py',
        'BLE001',
        'except Exception as error:',
    ): 'the merge tick judges every open PR in turn; one PR whose judgment raises (a git timeout, a forge '
    'call, a corrupt tree) is an error status on that PR and must not end the tick for the PRs after it',
    (
        'src/dev_lab/dev/forgemergeready.py',
        'BLE001',
        'except Exception as unposted:',
    ): 'posting the error status of a PR that could not be judged may itself fail for any reason; the cause '
    'is already said on stderr, so the tick moves on to the next PR',
    (
        'src/dev_lab/dev/famtests/testleaks.py',
        'S108',
        "WORDS: Final = ('mkdtemp', 'mkstemp', 'gettempdir', 'delete=False', '/tmp', ':\\\\', ':/')",
    ): "the reader's own pre-filter words: '/tmp' is the text it searches for, never a path it opens",
    (
        'tests/test_dev_tmpsweep.py',
        'PLC0415',
        'import _winapi',
    ): '_winapi exists only on Windows; the junction helper imports it on the branch that runs there',
    (
        'src/dev_lab/supervise/reading.py',
        'PLC0415',
        'import psutil',
    ): 'psutil is optional on a supervised host; importing it inside the check turns its absence into a '
    'reported anomaly instead of a supervisor that cannot start',
    (
        'src/dev_lab/supervise/components/resources.py',
        'BLE001',
        'except Exception:',
    ): 'a process sampled by psutil can vanish or be denied mid-read (several unrelated types); such a '
    'process is skipped as gone, never a crashed resource check',
    (
        'src/dev_lab/supervise/deploy.py',
        'S108',
        "CANDIDATE: Final = '/var/tmp/lab-supervise-candidate'",
    ): 'the candidate build lives on a Linux server under /var/tmp ON PURPOSE: outside the live tree and not '
    'swept by a reboot; a predictable name the supervisor tears down before each use (its owner is not checked)',
    (
        'src/dev_lab/supervise/loop.py',
        'BLE001',
        'except Exception as exc:',
    ): 'the supervisor loop isolates each component check: whatever a check raises becomes a CRITICAL '
    'anomaly naming the type, so one faulty component cannot stop supervision of the rest',
    (
        'src/dev_lab/supervise/remedy.py',
        'BLE001',
        'except Exception as exc:',
    ): 'a component-supplied remedy handler may raise anything; the failure is reported as the step '
    'outcome so the remedy ladder can escalate rather than the supervisor dying',
    (
        'src/dev_lab/dev/quantity_values.py',
        'BLE001',
        'except Exception:',
    ): 'folding every pint failure into one answer IS the contract; one typo must not crash the scan',
    (
        'tests/test_dev_hpc_records.py',
        'C901',
        'def __call__(self, command: str, stdin: str | None = None) -> str:',
    ): 'the fake cluster answers one branch per verb; splitting it hides which verbs the flow sends',
    (
        'tests/test_dev_hpc_records.py',
        'PLR0911',
        'def __call__(self, command: str, stdin: str | None = None) -> str:',
    ): 'the same fake: one return per verb it answers',
    (
        'tests/test_dev_hpc_records.py',
        'PLR0912',
        'def __call__(self, command: str, stdin: str | None = None) -> str:',
    ): 'the same fake: one branch per verb it answers',
    (
        'tests/test_arch_hpc_leaves_the_workstation_untouched.py',
        'call-overload',
        'return real_popen(argv, *args, **kw)',
    ): 'the spy forwards whatever Popen was called with; a pass-through cannot restate its overloads',
    (
        'src/dev_lab/dev/units.py',
        'C901',
        'def _python_signatures(text: str) -> Iterator[_Signature]:',
    ): 'one branch per AST node kind read; splitting it hides that the set is exhaustive',
    (
        'src/dev_lab/dev/unit_slices.py',
        'C901',
        'def _read_python(path: str, text: str, tokens: Collection[str], out: _Collector) -> None:',
    ): 'one branch per AST node kind read, and that set IS the slice list; splitting it hides a missing slice',
    (
        'src/dev_lab/dev/unit_slices.py',
        'C901',
        'def _read_binding(',
    ): 'one branch per assignment-target kind, each feeding a different slice; the dispatch is the table',
    (
        'src/dev_lab/dev/unit_slices.py',
        'C901',
        'def _read_rust(path: str, text: str, tokens: Collection[str], out: _Collector) -> None:',
    ): "a lexer's state machine: comment, string and code states in one loop, which is what a lexer is",
    (
        'tests/test_dev_shadow_build.py',
        'ARG001',
        'def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess:',
    ): 'a stand-in for maturin: it must ACCEPT the real call and ignore it',
    (
        'tests/test_dev_shadow_build.py',
        'ARG001',
        'def _fake_run(argv, *args: object, **kwargs: object) -> subprocess.CompletedProcess:',
    ): 'the same stand-in, in the arm that reads argv and ignores the rest',
    (
        'tests/test_dev_shadow_build.py',
        'ARG001',
        'def _fake_time_once(probe, shadow, **kwargs: object) -> float:',
    ): 'the ORDER of the arms is the whole subject; the timing arguments are deliberately ignored',
    (
        'tests/test_dev_rules.py',
        'S607',
        "['git', '-C', str(tmp_path), 'init'],",
    ): 'git through PATH in a scratch checkout the test builds; an absolute path is wrong on every box',
    (
        'tests/test_dev_rules.py',
        'S607',
        "['git', '-C', str(tmp_path), 'add', '-A'],",
    ): 'the same scratch checkout, staging the files the guard is then asked to read',
    (
        'tests/test_dev_collectscope.py',
        'S607',
        "['git', '-C', str(root), *arguments],",
    ): 'git through PATH building the scratch checkouts the local-name reader is then asked to read',
    (
        'tests/test_dev_purge.py',
        'S607',
        "subprocess.run(['git', '-C', str(root), *args], check=True, capture_output=True)",
    ): 'git through PATH building the scratch checkout the purge door is then asked to delete from',
    (
        'tests/test_dev_purge.py',
        'S607',
        "subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(keep.parent)], check=True, capture_output=True)",
    ): "Windows' own cmd through PATH planting the junction the purge door must refuse to follow",
    (
        'src/dev_lab/dev/accountsweep.py',
        'S607',
        "['crontab', '-l'],",
    ): "the account's own crontab through its PATH: this file is streamed, stdlib only, to a cluster account whose "
    'crontab lives at no path the workstation can know',
    (
        'src/dev_lab/dev/githooks/inprocess.py',
        'BLE001',
        'except Exception:',
    ): 'a hook row run in the runner`s interpreter must end as the subprocess would: an uncaught exception of any '
    'type is the interpreter`s exit 1 with its traceback, and the next row still runs',
    (
        'src/dev_lab/dev/branchnotices.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import pr_list',
    ): 'branchnotices runs inside git hooks on every commit and push; the forge client is read only on a '
    'cache miss, so the network leaf is imported there and a cache hit costs no import',
    (
        'src/dev_lab/dev/branchnotices.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'the same hook-latency reason: the client is built only on a cache miss, inside the bounded reader thread',
    (
        'src/dev_lab/dev/branchnotices.py',
        'BLE001',
        'except Exception:',
    ): 'the forge read runs in a daemon thread under a deadline beside a git verb; a notice must never fail '
    'the verb, and the forge client raises several unrelated types (network, JSON, auth)',
    (
        'src/dev_lab/dev/branchnotices.py',
        'S110',
        'except Exception:',
    ): 'the same thread: the failure is silent ON PURPOSE -- no notice is shown, and the next verb asks again',
    (
        'src/dev_lab/dev/branchnotices.py',
        'BLE001',
        'except Exception, SystemExit:',
    ): 'the hook entry point: whatever the report raises, including argparse SystemExit on a bad flag, the '
    'hook exits 0, because a notice must never fail a git verb (test_main_exits_zero_whatever_happens)',
    (
        'src/dev_lab/dev/branchnotices.py',
        'S110',
        'except Exception, SystemExit:',
    ): 'the same entry point: nothing is printed on failure because the hook line is informational only',
    (
        'src/dev_lab/dev/forgenotice.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import Marker, comment_list, marker',
    ): 'forgenotice is imported by the hook-path branchnotices and must stay a leaf at import; the forge '
    'modules load only when a notice is actually read from a PR comment',
    (
        'src/dev_lab/dev/forgenotice.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import pr_list',
    ): 'the same leaf-at-import reason: the PR list is read only by the CLI path that needs it',
    (
        'src/dev_lab/dev/forgenotice.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'the same leaf-at-import reason: the client is built only by the CLI entry point',
    (
        'src/dev_lab/dev/forgenotice.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import ForgeCallFailed',
    ): 'the same leaf-at-import reason: a forge failure is caught only by the CLI entry point',
    (
        'src/dev_lab/dev/forgenotice.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import load_policy',
    ): 'the same leaf-at-import reason: the lane policy is read only by the CLI entry point',
    (
        'src/dev_lab/dev/hookdispatch.py',
        'BLE001',
        'except Exception:',
    ): "a crashed hook handler is one stderr line, never the dispatcher's crash: every other row still answers",
    (
        'src/dev_lab/dev/hookdispatch.py',
        'override',
        'def encoding(self) -> str:',
    ): "a routed stream's encoding is its calling thread's target's, so it is a property where typeshed has a field",
    (
        'src/dev_lab/dev/machineguard.py',
        'PLC0415',
        'from dev_lab.dev.venvpath import running_interpreter',
    ): 'deferred: the machine-file guard imports nothing heavy on the hook path; only the rendered door text needs it',
    (
        'src/dev_lab/dev/toolrelease.py',
        'S310',
        "return urllib.request.Request(url, headers={'User-Agent': USER_AGENT})",
    ): "the URL is a pinned release's https download URL from the module's own table, never input",
    (
        'src/dev_lab/dev/toolrelease.py',
        'arg-type',
        'shutil.copyfileobj(body, out)',
    ): "urlopen's answer is a binary file object; typeshed types it as the union it opens",
    (
        'src/dev_lab/dev/toolrelease.py',
        'attr-defined',
        "with answer as body, to.open('wb') as out:",
    ): "urlopen's answer is a context manager at runtime; typeshed's union lacks it",
    (
        'src/dev_lab/dev/agenthooks/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hook_adoption import HookAdoption, render',
    ): 'hook_adoption sits ABOVE this hook-path leaf (it imports the deny table); only --family-rules reads it',
    (
        'src/dev_lab/dev/bringup.py',
        'PLC0415',
        'from dev_lab.dev import devhost',
    ): 'devhost imports bringup to wire its verb, so a module-scope import back is a cycle; walls() reads its door',
    (
        'src/dev_lab/dev/devhostadmit.py',
        'PLC0415',
        'from dev_lab.dev.planrunoffer import offered',
    ): 'planrunpreflight reads devhost, which wires this verb, and planrunoffer imports planrunpreflight names: a '
    'module-scope import is a cycle whenever planrunpreflight is imported first; only the live admit reads it',
    (
        'src/dev_lab/dev/testtemp.py',
        'PLC0415',
        'import pytest',
    ): 'script suites import this module where pytest is not installed; only the --basetemp refusal raises its error',
    (
        'src/dev_lab/dev/uvrelease.py',
        'PLR2004',
        'if not words or len(words[0]) != 64:',
    ): 'a sha256 is 64 hex digits: the length IS the format being checked',
    (
        'src/dev_lab/dev/uvrelease.py',
        'S310',
        'with urllib.request.urlopen(toolrelease.request(url), timeout=60) as body:',
    ): "the URL is the pinned uv release's https .sha256 URL from uv.toml's own table, never input",
    (
        'tests/test_dev_forgewaves.py',
        'E731',
        'send = lambda _t, r: calls.append(r) or (0, _STATUS)',
    ): 'a one-line recording fake handed to the code under test',
    (
        'tests/test_dev_toolrelease.py',
        'arg-type',
        'raise urllib.error.HTTPError(url, 403, reason, None, None)',
    ): 'the fake refusal needs no headers or body; the code under test reads only the status',
    (
        'tests/test_dev_toolrelease.py',
        'attr-defined',
        "seen.append(req.get_header('User-agent'))",
    ): 'the fake opener receives the Request the code built; typeshed types it as str | Request',
    (
        'src/dev_lab/dev/accountsweep.py',
        'PLC0415',
        'import pwd',
    ): 'POSIX-only module: getuid above already ruled Windows out, so a top-level import would break Windows',
    (
        'src/dev_lab/dev/ask.py',
        'PLC0415',
        'from dev_lab.dev import secretkit',
    ): 'secretkit reads git and the lock; only paid when a person is actually asked',
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.dev.gitdirs import checkout_of',
    ): "frozen runs in the write hook's hot path; only the hook entry pays for gitdirs",
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.dev.venvpath import running_interpreter',
    ): "the remedy's interpreter is resolved only when a refusal is written",
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.ops.consent.client import public_key',
    ): 'dev -> ops consent client: only a repo that declares frozen files pays for the client',
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.ops.consent.credential import ConsentRefused, verify',
    ): 'same: the credential verifier loads only when a receipt is judged',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev import tickholder',
    ): 'the hpcaccount package imports no verb at import time; the tick verb loads its own',
    (
        'tests/test_dev_accountsweep.py',
        'PLC0415',
        'import _winapi',
    ): 'Windows-only module, imported after the POSIX branch raised, so the checker reads _link alike on every OS',
    (
        'src/dev_lab/dev/task.py',
        'C901',
        'def _run(args: argparse.Namespace, cwd: Path) -> str:',
    ): "the task CLI's dispatch: one branch per verb, each a few lines",
    (
        'src/dev_lab/dev/task.py',
        'PLR0911',
        'def _run(args: argparse.Namespace, cwd: Path) -> str:',
    ): 'same dispatch: one return per verb',
    (
        'src/dev_lab/dev/task.py',
        'PLR0912',
        'def _run(args: argparse.Namespace, cwd: Path) -> str:',
    ): 'same dispatch: one branch per verb',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'the network client loads only for open/close, never for a read verb',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.issuekind import create',
    ): 'same: the issue client loads only when an issue is opened',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.servelock import held',
    ): 'the serve lock is read only on the verb that needs it',
    (
        'src/dev_lab/dev/_task_read.py',
        'arg-type',
        'return status(taskjournal.record(folder))',
    ): 'record() returns Record | None and the branch above already proved the folder holds one',
    (
        'src/dev_lab/dev/taskgrantstore.py',
        'PLC0415',
        'from dev_lab.dev.servelock import held',
    ): 'the prompt hook runs on every prompt and imports nothing it does not use',
    (
        'src/dev_lab/dev/taskgrantstore.py',
        'PLC0415',
        'from dev_lab.dev._task_io import commit, holding, locked',
    ): 'same prompt hook: the ledger commit loads only when a grant is shared (D163)',
    (
        'src/dev_lab/dev/taskgrantstore.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import ledger',
    ): 'same prompt hook: the ledger path loads only for the share-history door (D163)',
    (
        'src/dev_lab/dev/taskauthority.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import LedgerUnresolvedError, ledger',
    ): 'same prompt hook: the ledger loads only for a prompt that is a task command',
    (
        'src/dev_lab/dev/taskproof.py',
        'PLC0415',
        'from dev_lab.dev.harness import context',
    ): 'same prompt hook: the harness context loads only for a task command',
    (
        'src/dev_lab/dev/taskproof.py',
        'PLC0415',
        'from dev_lab.dev.native_session import session_of',
    ): 'same prompt hook: the session file loads only when a grant is spent',
    (
        'src/dev_lab/dev/taskauthority.py',
        'arg-type',
        'raw: object = json.load(stdin or sys.stdin)',
    ): 'sys.stdin is TextIO | None in typeshed; a hook always has one',
    (
        'src/dev_lab/dev/taskpublish.py',
        'S311',
        '_sleep(random.uniform(*RACE_BACKOFF_S))',
    ): 'a jitter between two racing ledger pushes, not a secret: no cryptographic randomness is asked for',
    (
        'src/dev_lab/dev/_dep_network.py',
        'ANN401',
        'def attempt(argv: Sequence[str], **options: Any) -> Any:',
    ): 'wraps an injected runner called as subprocess.run is, whose options and result are its own Any',
    (
        'src/dev_lab/dev/hpcaccount/look.py',
        'TRY004',
        'raise ValueError(msg)',
    ): 'route() answers a refusal as a str; the isinstance branch is that refusal, not a wrong type',
    (
        'tests/test_dev_forgehold.py',
        'arg-type',
        'decision = real(*args, **kwargs)',
    ): 'a spy forwarding the real judged() its own arguments, typed object to stay signature-agnostic',
    (
        'tests/test_dev_forgehosts_held_live.py',
        'arg-type',
        "assert forgehosts.mark_held(None, 'c/a', {'pid': 7, 'since': TICKED, 'phase': 'p'}, now=NOW) == 'edited'",
    ): 'the forge client is None because read_cards and publish are patched; nothing reaches it',
    (
        'src/dev_lab/dev/taskgate.py',
        'PLC0415',
        'from dev_lab.dev import task as door',
    ): 'task imports taskgate: the door loads only when a PR or issue opened, and a top-level import is a cycle',
    (
        'tests/test_dev_frozen.py',
        'S607',
        "subprocess.run(['git', *args], cwd=root, check=True, capture_output=True)",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_frozen.py',
        'index',
        'rows = {path: frozen.index_object(root, path)[1] for path in (_SETTINGS, _DOCS)}',
    ): 'index_object returns None for an untracked path; the fixture tracked both',
    (
        'tests/test_dev_storage_lock_objects.py',
        'arg-type',
        "assert forgeunit.main(['unit=x'], cwd=_checkout(tmp_path), client=object()) == 2",
    ): 'planted control: a client that is not one, to prove the Job is refused before any forge call',
    (
        'tests/test_dev_writeroots.py',
        'S108',
        (
            '# ruff: noqa: S108 -- /tmp and its kin are the SUBJECT: '
            'spelled paths a write must be refused into, never used'
        ),
    ): 'the guard under test refuses host temp roots, so the module spells them as inputs; nothing writes there',
    (
        'src/dev_lab/dev/task.py',
        'PLC0415',
        'from dev_lab.dev.branchdelete import DOOR, TASK_HEAD_DOORS',
    ): 'branchdelete pulls the forge client; only a close that names its head doors pays for it',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.branchdelete import TaskBranches',
    ): 'the branch prune and its network client load only on close',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.forge import fetch_origin',
    ): 'the forge CLI module is heavy; only close fetches origin',
    (
        'src/dev_lab/dev/corechange.py',
        'PLC0415',
        'from dev_lab.dev.rules import tracked_files',
    ): "the rules registry imports this module's row: a top-level import back is a cycle",
    (
        'src/dev_lab/dev/corechange.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import ledger',
    ): 'only a judged change set resolves the task ledger; an undeclared repo never pays',
    (
        'src/dev_lab/dev/corechange.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import policy_at',
    ): 'only a pushing repo reads its lane policy, in the pre-push row',
    (
        'src/dev_lab/ops/mailserve.py',
        'PLC0415',
        'from dev_lab.dev.forgework import Client',
    ): 'starts light: ops.config imports mailserve, so only the Gitea fallback reads the forge client',
    (
        'src/dev_lab/ops/mailserve.py',
        'PLC0415',
        'from dev_lab.dev.mail import GiteaMailbox',
    ): 'starts light: ops.config imports mailserve, so only the Gitea fallback reads the mail verb',
    (
        'src/dev_lab/dev/famfiles.py',
        'PLC0415',
        'from dev_lab.dev import agentsection',
    ): 'the light merge job reaches famfiles; agentsection pulls the rules registry, which the light door lacks',
    (
        'src/dev_lab/dev/nativefirst.py',
        'PLC0415',
        'from dev_lab.dev.rules import tracked_files',
    ): "the rules registry imports this module's row: a top-level import back is a cycle",
    (
        'src/dev_lab/dev/_ir_catalogue.py',
        'ANN401',
        'def _coherent_unit(text: str, where: str) -> Any:',
    ): "a pint Unit: lab_commons.quantity's registry is untyped, so the unit has no type to name",
    (
        'src/dev_lab/dev/_ir_runtime.py',
        'SLF001',
        "return cast('type[Fielded]', cls)._ir_fields",
    ): "fields_of: the one reader of the generated records' field table, through the protocol the runtime defines",
    (
        'src/dev_lab/dev/_ir_runtime.py',
        'SLF001',
        "return cast('Fielded', record)._ir_values()",
    ): "values_of: the one reader of the generated records' values, through the protocol the runtime defines",
    (
        'src/dev_lab/dev/heavyguard.py',
        'PLC0415',
        'import pytest',
    ): "mark_heavy_tests runs inside pytest; the guard's --admit hook path imports this module and never loads pytest",
    (
        'src/dev_lab/dev/heavyguard.py',
        'PLC0415',
        'from dev_lab.dev import hostclass',
    ): "the hosts-config read, only on a refusal: the guard's --admit hook path stays light when it admits",
    (
        'src/dev_lab/dev/vendorrow.py',
        'no-cover',
        "if (row.get('version'), row.get('home')) != (proposal.version, proposal.home):",
    ): "a read-back of _machinefile.merged's write: reachable only if merged regresses, which its own tests pin",
    (
        'tests/test_dev_baselines.py',
        'FBT001',
        'def test_a_declared_glob_matches_by_path_segment(path: str, matched: bool) -> None:',
    ): 'a parametrized case argument: pytest passes it by name, so the positional-bool hazard cannot occur',
    (
        'tests/test_dev_forgesecretnames.py',
        'arg-type',
        "held = ClientFacts(_Client(_TEA, {_TEA_SECRETS: [{'name': 'R'}]}))",
    ): 'a _Client stands in for the forge Client ClientFacts takes: a test double, not a subclass the checker sees',
    (
        'tests/test_dev_forgesecretnames.py',
        'arg-type',
        'refused = ClientFacts(_Client(_TEA, {}))',
    ): 'PLANTED CONTROL through the same _Client test double: a refused read is named, never "holds none"',
    (
        'src/dev_lab/dev/_ir_catalogue.py',
        'BLE001',
        'except Exception:',
    ): 'pint\'s refusals share no base class; every one means "not coherent SI"',
    (
        'src/dev_lab/dev/_ir_codec.py',
        'PLR0911',
        ('def _value_out(spec: F, value: object, units: Mapping[str, str], prefix: str, reference: object) -> object:'),
    ): 'one return per IR field kind: a dispatch, split further it only scatters the table',
    (
        'src/dev_lab/dev/_ir_codec.py',
        'SLF001',
        'fields = type(record)._ir_fields',
    ): "the generated record's field table is the codec's input; the runtime and codec own that private slot",
    (
        'src/dev_lab/dev/_ir_codec.py',
        'SLF001',
        'values = dict(zip((spec.name for spec in fields), record._ir_values(), strict=True))',
    ): "the generated record's value slot, read by the codec that owns the protocol",
    (
        'src/dev_lab/dev/_ir_runtime.py',
        'SLF001',
        '_merge(dims, value._ir_dims, path, type(value).__name__)',
    ): "the runtime owns the generated records' dims slot it merges",
    (
        'src/dev_lab/dev/_ir_runtime.py',
        'SLF001',
        'record._ir_set(tuple(values.values()), dims)',
    ): "the runtime sets the generated record's slots after validation; frozen records have no public setter",
    (
        'src/dev_lab/dev/ircheck.py',
        'BLE001',
        'except Exception:',
    ): 'pint\'s unit refusals share no base class; any of them means "not a unit", the answer wanted',
    (
        'src/dev_lab/dev/irhatch.py',
        'ARG002',
        'def initialize(self, version: str, build_data: dict) -> None:',
    ): "hatchling's build-hook signature; the hook uses neither argument",
    (
        'src/dev_lab/dev/irrust.py',
        'PLR0911',
        'def _check(ir: IR, f: Field, ref: TypeRef, var: str, path: str) -> list[str]:',
    ): 'one return per IR field kind: the Rust check emitter is a dispatch',
    (
        'src/dev_lab/dev/irrustpy.py',
        'PLR0911',
        'def _read(f: Field, ref: TypeRef, var: str, path: Path) -> str:',
    ): 'one return per IR field kind: the pyo3 reader emitter is a dispatch',
    (
        'src/dev_lab/dev/_ir_codec.py',
        'BLE001',
        'except Exception:',
    ): (
        'the IR boundary converts through user-declared unit and value hooks whose refusals share no base class; '
        'every one means "does not convert"'
    ),
    (
        'src/dev_lab/dev/cargostep.py',
        'PLC0415',
        'from dev_lab.dev.localpart import local_record, post_local',
    ): 'localpart imports this module at its top for the cargo part, so a top-level import here would be a cycle',
    (
        'src/dev_lab/dev/sectionrender.py',
        'ANN401',
        'def _table(document: Any, path: tuple[str, ...]) -> Table:',
    ): 'tomlkit documents and containers share no typed base the walk can name; the walk returns a typed Table',
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from dev_lab.dev import durations',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from dev_lab.dev.datedlog import UndeclaredOutput',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from dev_lab.dev.forge import UnreadableRemote',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from dev_lab.dev.partrows import needs_of_row',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from dev_lab.dev.platformparts import origin_url',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from lab_commons.compute import learned',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from lab_commons.compute.measured import Measured',
    ): _PLUGIN_DEFERRED,
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'from lab_commons.config import section',
    ): _PLUGIN_DEFERRED,
    (
        'tests/test_dev_testcost.py',
        'arg-type',
        "assert 'over this host test budget' in ClaimPass._beyond_test_budget(fits, part)",
    ): _CLAIMPASS_DOUBLE,
    (
        'tests/test_dev_testcost.py',
        'arg-type',
        "assert 'over this host test budget' in ClaimPass._beyond_test_budget(host, part)",
    ): _CLAIMPASS_DOUBLE,
    (
        'tests/test_dev_testcost.py',
        'arg-type',
        "assert ClaimPass._beyond_test_budget(host, request) == ''",
    ): _CLAIMPASS_DOUBLE,
    (
        'tests/test_dev_testcost.py',
        'arg-type',
        'why = ClaimPass._beyond_test_budget(host, part)',
    ): _CLAIMPASS_DOUBLE,
    (
        'src/dev_lab/dev/taskpublish.py',
        'PLC0415',
        'from dev_lab.dev.netverb import Diagnosis, run_network_verb',
    ): 'the network retry loop loads only when a ledger write landed and must be pushed',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.tick import prep_build',
    ): 'the package imports no verb: tick imports the package, so a top-level import would be a cycle',
    (
        'src/dev_lab/dev/hpcaccount/division.py',
        'PLC0415',
        'from lab_commons.hpc.reach import TABLE',
    ): 'every kit import must work on a lab-commons below the reach floor; only the reach question loads it',
    (
        'src/dev_lab/dev/hpcaccount/transport.py',
        'PLC0415',
        'from lab_commons.hpc.reach import require as declared',
    ): 'same: the reach declaration loads only when a transport opens, never on a kit import',
    (
        'src/dev_lab/dev/hpcaccount/spec.py',
        'PLC0415',
        'from dev_lab.dev.githubtests import on_github',
    ): 'githubtests imports this module (accounthost), so a top-level import would be a cycle',
    (
        'src/dev_lab/dev/ircheck.py',
        'PLR0911',
        'def _fits(ir: IR, ref: TypeRef, value: object) -> bool:',
    ): 'one return per IR type kind: a dispatch, split further it only scatters the table',
    (
        'src/dev_lab/dev/irrustpy.py',
        'PLR0911',
        'def _write(ir: IR, f: Field, ref: TypeRef, var: str) -> str:',
    ): 'one return per IR type kind: a dispatch, split further it only scatters the table',
    (
        'src/dev_lab/dev/irmodel.py',
        'PLR2004',
        "if 'one_of' in row and len(named['one_of']) < 2:",
    ): '"one of" needs two to choose from: the 2 is the definition, not a tunable',
    (
        'src/dev_lab/dev/forgesecrets.py',
        'ANN401',
        'def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:',
    ): _LAUNCH_KEYWORDS,
    (
        'src/dev_lab/ops/backup.py',
        'ANN401',
        'def _checked(argv: list[str], **kwargs: Any) -> None:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_commandpart.py',
        'ANN401',
        'def run(argv: list[str], **kwargs: Any) -> object:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_forgecoalesce_resolves.py',
        'ANN401',
        'def counted(argv: list[str], *args: object, **kwargs: Any) -> object:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_forgerequest_paths.py',
        'ANN401',
        'def counted(argv: list[str], *args: object, **kwargs: Any) -> object:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_forgereview_run.py',
        'ANN401',
        'def spy(argv: Sequence[str], **kw: Any) -> subprocess.CompletedProcess[Any]:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_memoryadds.py',
        'ANN401',
        'def counted(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_memoryadds.py',
        'ANN401',
        'def slow_probe(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_mergeaudit.py',
        'ANN401',
        'def guarded(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_mergeaudit.py',
        'ANN401',
        'def slow(argv: list[str], **kwargs: Any) -> None:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_mergeaudit.py',
        'ANN401',
        'def spy(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:',
    ): _LAUNCH_KEYWORDS,
    (
        'tests/test_dev_forgeissue.py',
        'ANN401',
        'def _plan(**over: Any) -> TaskPlan:',
    ): 'a TaskPlan field override: each keyword is replace()d onto a field of its own type (str or tuple[str, ...])',
    (
        'tests/test_dev_notices.py',
        'PLC0415',
        'import _winapi',
    ): '_winapi exists only on Windows; imported on the branch where an unprivileged symlink fails',
    (
        'tests/test_dev_hpcaccount_fleet.py',
        'PLC0415',
        'import _winapi',
    ): '_winapi exists only on Windows; imported on the branch that runs there',
    (
        'src/dev_lab/dev/venvprune.py',
        'PLC0415',
        'from lab_commons.box.disk import TREE, verdict',
    ): (
        'dep imports venvprune: a module-scope import of a lab-commons name a bump removed (TREE, 2026-12-02) '
        'kills dep before it can sync (DEP-SURVIVES-A-STALE-COMMONS); only a build reads it'
    ),
    (
        'src/dev_lab/dev/venvprune.py',
        'PLC0415',
        'from lab_commons.storage import free_floor',
    ): 'same: dep stays importable against a stale lab-commons; only a build reads the floor',
    (
        'src/dev_lab/dev/machinehooks.py',
        'PLC0415',
        'from dev_lab.dev.forgefeedstatus import stable_python',
    ): (
        'the SessionStart/Stop trampoline runs on every event under HOOK-UNDER-FIVE-SECONDS; the forge imports '
        'load only to find the stable interpreter'
    ),
    (
        'src/dev_lab/dev/machinehooks.py',
        'PLC0415',
        'from dev_lab.dev import sessioncheck',
    ): 'same trampoline: Stop never pays the SessionStart checks (repomaint, the venv and dep imports: seconds cold)',
    (
        'src/dev_lab/dev/machinehooks.py',
        'PLC0415',
        'from dev_lab.dev import sessionlanes',
    ): 'same trampoline: SessionStart never pays the Stop census and its forge-stamp imports',
    (
        'src/dev_lab/dev/machinehooks.py',
        'PLC0415',
        'from dev_lab.dev import machinereclaim',
    ): 'same trampoline: SessionStart never pays the reclaim pass and its branchset/venvprune imports',
    (
        'src/dev_lab/dev/taskdecider.py',
        'PLC0415',
        'from dev_lab.dev.native_session import machine_name',
    ): 'same prompt hook: the machine file loads only for a decider check',
    (
        'src/dev_lab/dev/_frozen_since.py',
        'PLC0415',
        'from dev_lab.dev.checkoutfollow import integration',
    ): "frozen runs in the write hook's hot path; only a rows judgment pays for the integration lookup",
    (
        'src/dev_lab/dev/_frozen_rows.py',
        'PLC0415',
        'from dev_lab.dev.taskjournal import USER_RULING, scan',
    ): "frozen's rows run in the write hook's hot path; only a commit that cites a ruling pays for the journal",
    (
        'src/dev_lab/dev/_branch_sweep.py',
        'PLC0415',
        'from dev_lab.dev import taskjournal',
    ): 'the ledger is read only when a stale head names a task',
    (
        'src/dev_lab/dev/_branch_sweep.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import ledger',
    ): (
        'dev_lab.dev.taskledger is deferred: only owner_of() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_dep_bootstrap.py',
        'E731',
        'build = lambda: sync(natives, buildidentity.reinstall(live, natives), census=census)',
    ): 'the deferred build is a thunk handed to the attempt loop; a def for one call adds a name and no meaning',
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev import _frozen_receipts, frozen',
    ): 'the freeze judgment',
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev.prheads import task_head',
    ): (
        'the forge read behind a pr/<task>/integration-<n> forum pass is paid only on such a branch, never by the '
        'commit hooks on any other (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev import _frozen_rows',
    ): 'the freeze judgment',
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev import _frozen_rows, frozen',
    ): 'the freeze judgment',
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev import taskledger',
    ): 'only a grant pays for the ledger',
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev._frozen_receipts import Row',
    ): (
        'dev_lab.dev._frozen_receipts is deferred: only the path that uses it needs it, so importing this module '
        'stays light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev._frozen_since import git_or_none',
    ): "the frozen module's git reads",
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev._frozen_since import ledger_journal',
    ): (
        'dev_lab.dev._frozen_since is deferred: only _journal() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev.family import declared_table',
    ): (
        'dev_lab.dev.family is deferred: only _repo_at() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import load_policy',
    ): (
        'dev_lab.dev.lanepolicy is deferred: only trunk_of() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev.taskjournal import USER_RULING',
    ): (
        'dev_lab.dev.taskjournal is deferred: only grant_problems() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev.taskjournal import scan',
    ): (
        'dev_lab.dev.taskjournal is deferred: only _decisions() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev import frozen',
    ): (
        'dev_lab.dev is deferred: only covered_by() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev.frozen import RECEIPT_FILE',
    ): (
        'dev_lab.dev.frozen imports this module, so a module-scope import back is a cycle; it is resolved in '
        'retired_format_refusal'
    ),
    (
        'src/dev_lab/dev/_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev.frozen import RECEIPT_FILE, python_of',
    ): (
        'dev_lab.dev.frozen imports this module, so a module-scope import back is a cycle; it is resolved in '
        'retired_format_refusal'
    ),
    (
        'src/dev_lab/dev/_frozen_apply.py',
        'PLC0415',
        'from dev_lab.dev import _frozen_forum, frozen',
    ): 'dev_lab.dev.frozen imports this module, so a module-scope import back is a cycle; it is resolved in apply',
    (
        'src/dev_lab/dev/_frozen_apply.py',
        'PLC0415',
        'from dev_lab.dev import frozen',
    ): (
        'dev_lab.dev.frozen imports this module, so a module-scope import back is a cycle; it is resolved in '
        'base_of, passed and repair'
    ),
    (
        'src/dev_lab/dev/_frozen_apply.py',
        'PLC0415',
        'from dev_lab.dev._frozen_since import git_or_none',
    ): 'only a repair reads git history, so only it pays for the frozen git reads',
    (
        'src/dev_lab/dev/_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev.frozen import SELF',
    ): 'the freeze module imports this one',
    (
        'src/dev_lab/dev/_frozen_receipts.py',
        'TRY004',
        'raise ValueError(msg)',
    ): 'every malformed receipt is one ValueError for its reader, whatever shape was wrong',
    (
        'src/dev_lab/dev/_frozen_since.py',
        'PLC0415',
        'from dev_lab.dev import frozen',
    ): 'the freeze module imports this one',
    (
        'src/dev_lab/dev/_frozen_since.py',
        'PLC0415',
        'from dev_lab.dev import taskledger, taskpublish',
    ): 'only a citing commit pays for the ledger',
    (
        'src/dev_lab/dev/_frozen_since.py',
        'PLC0415',
        'from dev_lab.dev._task_io import git as ledger_git',
    ): 'only a citing commit reads the ledger',
    (
        'src/dev_lab/dev/_netverb_push.py',
        'PLR2004',
        "if len(rest) != 2 or any(w.startswith('-') for w in rest):",
    ): 'a git push argv shape: exactly <remote> <refspec>, and -C takes one path -- git syntax, not a tunable',
    (
        'src/dev_lab/dev/_netverb_push.py',
        'PLR2004',
        "if words[1:2] == ['-C'] and len(words) > 2:",
    ): 'a git push argv shape: exactly <remote> <refspec>, and -C takes one path -- git syntax, not a tunable',
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev import _task_lock',
    ): (
        'dev_lab.dev is deferred: only locked() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/_task_io.py',
        'PLC0415',
        'from dev_lab.dev.taskpublish import request',
    ): 'it reads GIT and git from here',
    (
        'src/dev_lab/dev/_userwords.py',
        'attr-defined',
        "stream.reconfigure(encoding='utf-8')",
    ): 'reconfigure exists on the real text stream; the declared type is the TextIO protocol that lacks it',
    (
        'src/dev_lab/dev/accountsweep.py',
        'S607',
        "['squeue', '-h', '-u', getpass.getuser(), '-o', '%i %j %Z %k'],",
    ): "squeue is the cluster's scheduler on the account's PATH; its location differs per cluster",
    (
        'src/dev_lab/dev/allocation.py',
        'PLC0415',
        'from dev_lab.dev import accounthost',
    ): (
        'dev_lab.dev is deferred: only reachable() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/allocation.py',
        'PLC0415',
        'from dev_lab.dev.devdeclared import declared',
    ): (
        'dev_lab.dev.devdeclared is deferred: only reachable() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/allocation.py',
        'PLC0415',
        'from lab_commons import config as machineconfig',
    ): (
        'lab_commons is deferred: only config_clone() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/boardroll.py',
        'BLE001',
        'except Exception as failed:',
    ): 'one board failing to roll is reported by name and the sweep goes on to the next board',
    (
        'src/dev_lab/dev/boardroll.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'forge only when ticking',
    (
        'src/dev_lab/dev/boardroll.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for as client_of',
    ): 'forge only when ticking',
    (
        'src/dev_lab/dev/devhost.py',
        'BLE001',
        'except Exception as failed:',
    ): 'a host file that fails to render is reported with its cause; the render of the others continues',
    (
        'src/dev_lab/dev/diskusage.py',
        'PLC0415',
        'from ctypes import wintypes',
    ): (
        'ctypes is deferred: only loaded_images() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/diskusage.py',
        'PLC0415',
        'import ctypes',
    ): (
        'ctypes is deferred: only loaded_images() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/diskusage.py',
        'PLR2004',
        'if loaded is None or path.stat().st_nlink < 2:',
    ): 'a hardlink count of 2 or more is what marks a shared file; the number is the definition',
    (
        'src/dev_lab/dev/famfiles.py',
        'PLC0415',
        'from dev_lab.dev._frozen_receipts import is_retired_format',
    ): (
        'dev_lab.dev._frozen_receipts is deferred: only migrate_receipt() needs it, so importing this module '
        'stays light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/famfiles.py',
        'PLC0415',
        'from dev_lab.dev.frozen import RECEIPT_FILE',
    ): (
        'dev_lab.dev.frozen is deferred: only migrate_receipt() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forge.py',
        'PLC0415',
        'from dev_lab.dev import netverb',
    ): '1.2 s of imports; `python -m` this module must start light',
    (
        'src/dev_lab/dev/forgebreakglass.py',
        'PLC0415',
        'from dev_lab.dev import breakglassaudit',
    ): '5 s of imports only `audit` reads (2026-12-05)',
    (
        'src/dev_lab/dev/forgebreakglass.py',
        'PLC0415',
        'from dev_lab.dev import forgelanding',
    ): '4 s of imports, read only when a merge is gated',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import _forgecli_args',
    ): "the pr verbs' table, read only for a pr verb",
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import forgedraft, prcurrent',
    ): 'a door, imported when its verb runs',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import forgefirstreview_cli, forgereview_bundle, forgetakeover',
    ): (
        'dev_lab.dev is deferred: only _review() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import forgelandingboard, forgepause',
    ): 'a door, imported when its verb runs',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import forgeserve, servelock',
    ): 'a door, imported when its verb runs',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import forgetaskplan, prcurrent, prheads',
    ): 'a door, imported when its verb runs',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import lockpins',
    ): "a verb's door, kept off the light start",
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev import metrics',
    ): 'read once the verb is done, never to start it',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev.checkout import git_out',
    ): (
        'dev_lab.dev.checkout is deferred: only env_behind_lock() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev.family import retired_table_wall',
    ): (
        'dev_lab.dev.family is deferred: only _walled() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import ForgeCallFailed',
    ): 'kept off the light start',
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev.forgegates import ready_walls',
    ): (
        'dev_lab.dev.forgegates is deferred: only _drafted() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forgecli.py',
        'PLC0415',
        'from dev_lab.dev.venvpath import current_os_name, remedy_interpreter',
    ): (
        'dev_lab.dev.venvpath is deferred: only env_behind_lock() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forgefeedstatus.py',
        'PLC0415',
        'from dev_lab.dev.venvfollow import kit_lag',
    ): "the follow's import set, kept off the light start",
    (
        'src/dev_lab/dev/forgegates.py',
        'E731',
        'inherited = lambda: base_reds(client, pull)',
    ): 'gate inputs are deferred thunks evaluated only when the gate that needs them runs',
    (
        'src/dev_lab/dev/forgegates.py',
        'E731',
        'parts = lambda: parts_gap(root, client, pull, inherited=inherited)',
    ): 'gate inputs are deferred thunks evaluated only when the gate that needs them runs',
    (
        'src/dev_lab/dev/forgehttpcache.py',
        'PLR2004',
        "counted = row.get('kind') == 'sent' and row.get('status') != 304",
    ): 'HTTP 304 Not Modified is the protocol status a conditional read answers, not a tunable',
    (
        'src/dev_lab/dev/forgepublish.py',
        'PLC0415',
        'from dev_lab.dev.forgerequestfull import main as full_main',
    ): 'its own door, imported on use',
    (
        'src/dev_lab/dev/forgetick.py',
        'override',
        'def __iadd__(self, lines: Iterable[str]) -> Self:',
    ): 'the line accumulator returns Self from += so a tick keeps one collector; the list base types it as list',
    (
        'src/dev_lab/dev/forgework.py',
        'ANN401',
        'def _cached(self, write: Write) -> Any:',
    ): "the cache returns whatever the wrapped forge write returns; its type is the caller's",
    (
        'src/dev_lab/dev/forum.py',
        'ANN401',
        'def call(self, method: str, path: str) -> Any:',
    ): "the forge's JSON body: any JSON value, typed by the route that reads it",
    (
        'src/dev_lab/dev/forum.py',
        'PLC0415',
        'from dev_lab.dev._forgefeed_hear import ledger_seats',
    ): 'read only by census and watch',
    (
        'src/dev_lab/dev/forum.py',
        'PLC0415',
        'from dev_lab.dev.checkout import git_out',
    ): (
        'dev_lab.dev.checkout is deferred: only integration_pushes() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forum.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'the one forge client',
    (
        'src/dev_lab/dev/forum.py',
        'PLC0415',
        'from dev_lab.dev.netverb import run_network_verb',
    ): (
        'dev_lab.dev.netverb is deferred: only integration_pushes() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/forum.py',
        'PLR2004',
        'if len(bits) == 3:',
    ): 'a forum reference has exactly three parts (owner/repo#n); the count is the syntax',
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.dev._frozen_since import git_or_none',
    ): (
        'dev_lab.dev._frozen_since is deferred: only _check_deferred_to() needs it, so importing this module '
        'stays light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/frozen.py',
        'PLC0415',
        'from dev_lab.dev.harness import child_env',
    ): 'only a draft pays for it',
    (
        'src/dev_lab/dev/githooks/_rowdoor.py',
        'PLC0415',
        'from dev_lab.dev.commitmsg import EXPECTED',
    ): 'read only when that row failed',
    (
        'src/dev_lab/dev/githooks/_rowdoor.py',
        'PLC0415',
        'from dev_lab.dev.mergeaudit import TRAILER',
    ): 'read only when that row failed',
    (
        'src/dev_lab/dev/githooks/kitlag.py',
        'PLC0415',
        'from dev_lab.dev.mainsync import registered, tracking',
    ): "mainsync's graph imports the hook runner",
    (
        'src/dev_lab/dev/hookslive.py',
        'BLE001',
        'except Exception:',
    ): 'HOOKS-LIVE-OR-LOUD reports any failure of the probe as a dead-hook finding rather than crashing session start',
    (
        'src/dev_lab/dev/hookslive.py',
        'PLC0415',
        'from dev_lab.dev.devdeclared import this_machine',
    ): 'the machine file, only when diagnosing',
    (
        'src/dev_lab/dev/hostclass.py',
        'PLC0415',
        'from dev_lab.dev.native_session import machine_name',
    ): 'the machine file, only for this check',
    (
        'src/dev_lab/dev/hpcaccount/__init__.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount import cronowner',
    ): 'the package imports no verb',
    (
        'src/dev_lab/dev/hpcaccount/cronline.py',
        'PLR2004',
        'if step < 60:',
    ): 'sixty seconds in a minute: a step under one minute cannot be a cron line',
    (
        'src/dev_lab/dev/hpcaccount/division.py',
        'PLC0415',
        'from dev_lab.dev import devhost',
    ): 'the render stack only on refusal',
    (
        'src/dev_lab/dev/hpcaccount/division.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.session import looked_for',
    ): 'the consent stack only on refusal',
    (
        'src/dev_lab/dev/hpcaccount/lookproc.py',
        'PLR2004',
        'if not (text.isascii() and text.isdigit()) or int(text) < 2:',
    ): 'pids 0 and 1 are the idle and init processes, never a session to look up',
    (
        'src/dev_lab/dev/hpcaccount/tickquota.py',
        'FBT001',
        'def _sweep(root: str, full: bool) -> object:',
    ): 'the sweep callable mirrors the scheduler signature it is registered under, which passes full positionally',
    (
        'src/dev_lab/dev/hpcaccount/tickquota.py',
        'FBT003',
        'sweep(root, False)',
    ): 'the scheduler signature passes full positionally; the two calls are the light and the full sweep',
    (
        'src/dev_lab/dev/hpcaccount/tickquota.py',
        'FBT003',
        'sweep(root, True)',
    ): 'the scheduler signature passes full positionally; the two calls are the light and the full sweep',
    (
        'src/dev_lab/dev/landingfolds.py',
        'BLE001',
        'except Exception as error:',
    ): 'a fold that fails to close or post is named in the landing report; the landing does not stop on it',
    (
        'src/dev_lab/dev/landingfolds.py',
        'BLE001',
        'except Exception as unposted:',
    ): 'a fold that fails to close or post is named in the landing report; the landing does not stop on it',
    (
        'src/dev_lab/dev/landwait.py',
        'BLE001',
        'except Exception as failed:',
    ): 'a wait that fails is reported with its cause and the landing is left as it stood',
    (
        'src/dev_lab/dev/lockreach.py',
        'PLR2004',
        'if len(sides) != 2:',
    ): 'a lock line is exactly two sides (holder, reach); the count is the format',
    (
        'src/dev_lab/dev/machinehooks.py',
        'PLC0415',
        'from dev_lab.dev.forgefeedstatus import KIT_RULE, refresh_door',
    ): 'run-time only, as _stable',
    (
        'src/dev_lab/dev/machinereclaim.py',
        'PLC0415',
        'import ctypes',
    ): (
        'ctypes is deferred: only lower_priority() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/nativeprebuilt.py',
        'PLC0415',
        'from dev_lab.dev import forgerecords',
    ): 'the forge client is loaded only when the switch is on',
    (
        'src/dev_lab/dev/nativeprebuilt.py',
        'PLC0415',
        'from dev_lab.dev.checkoutfollow import integration',
    ): 'read only once a native part passed',
    (
        'src/dev_lab/dev/nativeprebuilt.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): (
        'dev_lab.dev.forgeclient is deferred: only resolved() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/nativeprebuilt.py',
        'PLR0917',
        'def _fetch(',
    ): 'the fetch takes the identity parts positionally as the prebuilt store names them',
    (
        'src/dev_lab/dev/nativeprebuilt.py',
        'PLR2004',
        'if len(parts) < 5:',
    ): 'a prebuilt name carries at least five dash-separated parts; the count is the naming scheme',
    (
        'src/dev_lab/dev/openfix.py',
        'BLE001',
        'except Exception as exc:',
    ): '`task next` must never fail because the open-FIX probe failed; the probe reports nothing and next goes on',
    (
        'src/dev_lab/dev/openfix.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'a network leaf, read only by task next',
    (
        'src/dev_lab/dev/openfix.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import pr_list',
    ): (
        'dev_lab.dev.forgepulls is deferred: only task_line() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/openfix.py',
        'PLC0415',
        'from dev_lab.dev.landwait import FIX_WARNING, latest_at',
    ): (
        'dev_lab.dev.landwait is deferred: only task_line() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/openfix.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import load_policy',
    ): (
        'dev_lab.dev.lanepolicy is deferred: only task_line() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/platformparts.py',
        'PLC0415',
        'from dev_lab.dev.famtests.alwayson import resource_nodes',
    ): 'pulls pytest; only a split collects',
    (
        'src/dev_lab/dev/prlanded.py',
        'PLC0415',
        'from dev_lab.dev import task as door',
    ): "the door's imports only when a rescue lands",
    (
        'src/dev_lab/dev/prlanded.py',
        'PLR2004',
        "if len(parts) < 3 or parts[0] != 'pr':",
    ): 'a task branch is pr/<task>/<feature>: at least three segments, the branch scheme itself',
    (
        'src/dev_lab/dev/reclaimrun.py',
        'PLC0415',
        'from dev_lab.dev._branch_sweep import sweep',
    ): 'the forge client is built only for an origin run',
    (
        'src/dev_lab/dev/reclaimrun.py',
        'PLC0415',
        'from dev_lab.dev.forge import fetch_origin',
    ): (
        'dev_lab.dev.forge is deferred: only _origin() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/reclaimrun.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): (
        'dev_lab.dev.forgeclient is deferred: only _origin() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/reclaimrun.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import ForgeCallFailed',
    ): (
        'dev_lab.dev.forgefailure is deferred: only _origin() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/reclaimrun.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import ListingIncomplete',
    ): (
        'dev_lab.dev.forgepulls is deferred: only _origin() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/relock.py',
        'PLC0415',
        'from dev_lab.dev.drift import alarm_of, relock_finding',
    ): "drift reads this module's TITLE",
    (
        'src/dev_lab/dev/relock.py',
        'PLC0415',
        'from dev_lab.dev.forgealarm import DRIFT, Alarm, sound',
    ): (
        'dev_lab.dev.forgealarm is deferred: only main() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/relock.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): (
        'dev_lab.dev.forgeclient is deferred: only main() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/relock.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import pr_list',
    ): (
        'dev_lab.dev.forgepulls is deferred: only main() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/relock.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import load_policy',
    ): (
        'dev_lab.dev.lanepolicy is deferred: only main() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/retired.py',
        'FIX002',
        '# TODO(D625 B pending):  # noqa: FIX002, TD003',
    ): 'the pending half of D625 B is a tracked ruling, named in the TODO itself',
    (
        'src/dev_lab/dev/retired.py',
        'TD003',
        '# TODO(D625 B pending):  # noqa: FIX002, TD003',
    ): 'the TODO cites its ruling (D625 B) in place of an issue link',
    (
        'src/dev_lab/dev/scratch.py',
        'PLR2004',
        "if len(rest) != 3 or rest[1] != '--as':",
    ): 'the scratch verb is exactly <path> --as <class>; the count is the argv syntax',
    (
        'src/dev_lab/dev/scratchcensus.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.session import INTEGRATOR, held',
    ): 'the consent client, only on a tick',
    (
        'src/dev_lab/dev/sessioncheck.py',
        'PLC0415',
        'from dev_lab.dev.forgefeedstatus import NoStableInterpreter, stable_python',
    ): "the forge's imports",
    (
        'src/dev_lab/dev/sessionlanes.py',
        'PLC0415',
        'from dev_lab.dev.lanepolicy import load_policy',
    ): 'the lane policy is read only for an unpushed feature lane, off the Stop hook light start',
    (
        'src/dev_lab/dev/sessionlanes.py',
        'PLC0415',
        'from dev_lab.dev.landwait import STOP_DEADLINE_S, waiting',
    ): 'the land-wait forge read only for a task branch with unpushed commits, off the Stop hook light start',
    (
        'src/dev_lab/dev/taskremind.py',
        'PLC0415',
        'from dev_lab.dev.landwait import waiting',
    ): 'the forge client only for a task branch with unpushed commits: the Stop row imports none otherwise',
    (
        'tests/test_dev_toolcensus.py',
        'E731',
        "ok = lambda _p: (True, 'install complete')",
    ): 'a one-line fake probe handed to the code under test',
    (
        'src/dev_lab/dev/sessionlanes.py',
        'PLC0415',
        'from dev_lab.dev.forgeclient import client_for',
    ): 'the forge only when a seat is named',
    (
        'src/dev_lab/dev/sessionlanes.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import pr_list',
    ): (
        'dev_lab.dev.forgepulls is deferred: only _declared_open_bodies() needs it, so importing this module '
        'stays light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/sessionowner.py',
        'PLC0415',
        'from ctypes import wintypes',
    ): 'ctypes is deferred: only _windows() needs it, so importing this module stays light (HOOK-UNDER-FIVE-SECONDS)',
    (
        'src/dev_lab/dev/sessionowner.py',
        'PLC0415',
        'import ctypes',
    ): 'ctypes is deferred: only _windows() needs it, so importing this module stays light (HOOK-UNDER-FIVE-SECONDS)',
    (
        'src/dev_lab/dev/sessionowner.py',
        'no-cover',
        'def _windows(pid: int) -> dict[str, str] | None:',
    ): 'the Windows process reader runs only on Windows; the Linux suite cannot cover it',
    (
        'src/dev_lab/dev/shellplace.py',
        'S108',
        "if text == '/tmp' or text.startswith('/tmp/'):",
    ): "Git Bash's /tmp spelling is recognized to translate it, never written to",
    (
        'src/dev_lab/dev/sshhold.py',
        'PLC0415',
        'from dev_lab.ops.installunits import SUDO_DOOR',
    ): 'read only on that refusal',
    (
        'src/dev_lab/dev/task.py',
        'arg-type',
        'super().__init__(*args, **kwargs)',
    ): 'the argparse subclass forwards its constructor arguments unchanged to ArgumentParser',
    (
        'src/dev_lab/dev/taskauthority.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import LedgerUnresolvedError',
    ): (
        'dev_lab.dev.taskledger is deferred: only _approve_door() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/taskbacklog.py',
        'PLC0415',
        'from dev_lab.dev._task_journal import append',
    ): 'the journal door imports the ledger graph',
    (
        'src/dev_lab/dev/taskbacklog.py',
        'PLC0415',
        'from dev_lab.dev.mainsync import tracking',
    ): 'mainsync pulls the forge and box stacks onto the hook path; only map_rows reads it (test_dev_hook_budget)',
    (
        'src/dev_lab/dev/livesession.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.session import role_checkout',
    ): 'the role check pulls the consent stack; the light merge door imports livesession without it',
    (
        'src/dev_lab/dev/hpcaccount/session.py',
        'PLC0415',
        'from dev_lab.ops.consent.client import public_key',
    ): 'the consent client pulls the ops stack onto the hook path; only a held-role check reads the key',
    (
        'src/dev_lab/dev/forgelandverdict.py',
        'PLC0415',
        'from dev_lab.dev.forgepulls import comment_list, pr_list',
    ): 'the walls read only the verdict grammar on the hook path; the forge client loads where sources() reads',
    (
        'src/dev_lab/dev/taskmodules.py',
        'PLC0415',
        'from dev_lab.dev._task_record import current',
    ): (
        'dev_lab.dev._task_record is deferred: only rulings_digest() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/taskpublish.py',
        'PLC0415',
        'from dev_lab.dev.netverb import run_network_verb',
    ): 'the retry loop, only when a reader runs',
    (
        'src/dev_lab/dev/taskpublish.py',
        'PLC0415',
        'from dev_lab.dev.servelock import held',
    ): (
        'dev_lab.dev.servelock is deferred: only drain() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/taskpublish.py',
        'PLC0415',
        'import lab_commons.launch as _door',
    ): 'only a write pays for the launcher',
    (
        'src/dev_lab/dev/testcost.py',
        'PLC0415',
        'import pytest',
    ): (
        'pytest is deferred: only the path that uses it needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/venvpointer.py',
        'PLC0415',
        'from ctypes import wintypes',
    ): (
        'ctypes is deferred: only _retarget_junction() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/venvpointer.py',
        'PLC0415',
        'from dev_lab.dev.storage import bound_root',
    ): 'lazy: venvpath resolves through this module',
    (
        'src/dev_lab/dev/venvpointer.py',
        'PLC0415',
        'import ctypes',
    ): (
        'ctypes is deferred: only _retarget_junction() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/venvpointer.py',
        'PLC0415',
        'import struct',
    ): (
        'struct is deferred: only _retarget_junction() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/dev/venvshare.py',
        'assignment',
        'parser.optionxform = str',
    ): 'configparser keeps key case only when optionxform is replaced by str, its documented idiom',
    (
        'src/dev_lab/dev/venvshare.py',
        'method-assign',
        'parser.optionxform = str',
    ): 'configparser keeps key case only when optionxform is replaced by str, its documented idiom',
    (
        'src/dev_lab/ops/configcheck.py',
        'PLC0415',
        'from dev_lab.dev import taskmodules',
    ): 'the ledger, only when the CLI runs',
    (
        'src/dev_lab/ops/configcheck.py',
        'PLC0415',
        'from dev_lab.dev.taskledger import ledger',
    ): (
        'dev_lab.dev.taskledger is deferred: only open_tasks() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'PLC0415',
        'from dev_lab.dev.hookbypass import subject_problem',
    ): (
        'dev_lab.dev.hookbypass is deferred: only _bypass_current() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'PLC0415',
        'import ctypes',
    ): (
        'ctypes is deferred: only _is_console() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'PLC0415',
        'import msvcrt',
    ): (
        'msvcrt is deferred: only _is_console() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'attr-defined',
        'handle = msvcrt.get_osfhandle(stream.fileno())',
    ): 'msvcrt/windll exist only on Windows, where this branch runs; the type checker reads the Linux stubs',
    (
        'src/dev_lab/ops/consent/client.py',
        'attr-defined',
        'return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))',
    ): 'msvcrt/windll exist only on Windows, where this branch runs; the type checker reads the Linux stubs',
    (
        'src/dev_lab/dev/checkout.py',
        'PLC0415',
        'from dev_lab.dev.storage import worktrees_root',
    ): (
        'dev_lab.dev.storage is deferred: only orphan_directories() needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'PLC0415',
        'from dev_lab.dev.datedlog import date_parts',
    ): (
        'dev_lab.dev.datedlog is deferred: only code_file() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/consent/client.py',
        'PLC0415',
        'from dev_lab.dev.storage import output_path',
    ): (
        'dev_lab.dev.storage is deferred: only code_file() needs it, so importing this module stays light '
        '(HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/installunits.py',
        'PLC0415',
        'from dev_lab.ops.upgradefollow import TIMER',
    ): (
        'dev_lab.ops.upgradefollow is deferred: only _upgrade_follow() needs it, and its follow graph is heavy '
        'for a reader of the unit constants'
    ),
    (
        'src/dev_lab/ops/installunits.py',
        'PLC0415',
        'from dev_lab.ops.upgradefollow import AUDIT',
    ): (
        'dev_lab.ops.upgradefollow is deferred: only _supervise() needs it, and its follow graph is heavy '
        'for a reader of the unit constants'
    ),
    (
        'src/dev_lab/ops/giteaadmin.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import Answer, ForgeCallFailed, retried',
    ): 'see the note at the imports',
    (
        'src/dev_lab/ops/giteaadmin.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import RATE_HEADERS, Answer',
    ): 'see the note at the imports',
    (
        'src/dev_lab/ops/giteaadmin.py',
        'PLC0415',
        'from dev_lab.dev.forgefailure import UNAUTHENTICATED, diagnose',
    ): 'see the note at the imports',
    (
        'src/dev_lab/ops/giteaadmin.py',
        'PLC0415',
        'from dev_lab.dev.netverb import Diagnosis',
    ): (
        'dev_lab.dev.netverb is deferred: only the path that uses it needs it, so importing this module stays '
        'light (HOOK-UNDER-FIVE-SECONDS)'
    ),
    (
        'src/dev_lab/ops/upgradefollow.py',
        'PLC0415',
        'from dev_lab.ops.installunits import SUPERVISE',
    ): 'installunits imports this module',
    (
        'tests/test_dev_boardroll.py',
        'ANN401',
        'def call(self, method: str, path: str, payload: Any = None) -> Any:',
    ): "a recording test double forwards whatever the wrapped call returns; its type is the real callee's",
    (
        'tests/test_dev_boardroll.py',
        'arg-type',
        "assert 'rolls over with --apply' in boardroll.roll(forge)[0]",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_boardroll.py',
        'arg-type',
        'assert boardroll.roll(forge, apply=True) == ()',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_boardroll.py',
        'arg-type',
        'boardroll.roll(forge, apply=True)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_branchprune.py',
        'ANN401',
        'def counted(*args: Any, **kwargs: Any) -> Any:',
    ): "subprocess.run's own signature",
    (
        'tests/test_dev_branchprune_sweep.py',
        'E731',
        'later = lambda: 10**10',
    ): 'a clock far past every tip',
    (
        'tests/test_dev_branchset_discard.py',
        'PLC0415',
        'from dev_lab.dev import branchset',
    ): (
        'the test imports dev_lab.dev inside '
        'test_cjk_approval_words_round_trip_byte_exact_through_a_cp1252_pipe, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_branchset_discard.py',
        'PLC0415',
        'import io',
    ): (
        'the test imports io inside test_cjk_approval_words_round_trip_byte_exact_through_a_cp1252_pipe, after '
        'its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_branchset_discard.py',
        'PLC0415',
        'import sys',
    ): (
        'the test imports sys inside test_cjk_approval_words_round_trip_byte_exact_through_a_cp1252_pipe, after '
        'its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_closedpush.py',
        'PLC0415',
        'from dev_lab.dev import closedpush',
    ): (
        'the test imports dev_lab.dev inside '
        'test_the_printed_refusal_names_its_door_on_a_line_the_wall_ledger_reads, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_closedpush.py',
        'PLC0415',
        'from dev_lab.dev._walls_text import names_its_door',
    ): (
        'the test imports dev_lab.dev._walls_text inside '
        'test_the_printed_refusal_names_its_door_on_a_line_the_wall_ledger_reads, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_closedpush.py',
        'PLC0415',
        'import io',
    ): (
        'the test imports io inside test_the_printed_refusal_names_its_door_on_a_line_the_wall_ledger_reads, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_closedpush.py',
        'method-assign',
        'forge._page = page',
    ): 'the test replaces one method of a real object with a recording stub',
    (
        'tests/test_dev_commitmsg.py',
        'PLC0415',
        'from dev_lab.dev.githooks._rowdoor import door_lines',
    ): "the runner's door, not this module's",
    (
        'tests/test_dev_commitmsg.py',
        'PLC0415',
        'from dev_lab.dev.githooks.table import Hook',
    ): (
        'the test imports dev_lab.dev.githooks.table inside '
        'test_the_hook_runner_names_the_form_on_any_failure_of_the_row, after its environment and monkeypatches '
        'are in place'
    ),
    (
        'tests/test_dev_deny_nobackup_segment.py',
        'union-attr',
        "@pytest.mark.parametrize('command', [str(c) for c in NO_BACKUP_COPIES['refuses']])",
    ): 'the test asserts on a value the line before proves present; a None here is the failure the assert reports',
    (
        'tests/test_dev_dep_sync_failure_refusal.py',
        'arg-type',
        'run=lambda *_a, **_k: None, environment={}, census=None,',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forge_env_behind_lock.py',
        'PLC0415',
        'from dev_lab.dev._walls_text import names_its_door',
    ): (
        'the test imports dev_lab.dev._walls_text inside '
        'test_a_write_verb_behind_the_lock_warns_naming_both_doors_and_runs_on, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_forge_pr_edit.py',
        'PLC0415',
        'from dev_lab.dev._walls_text import names_its_door',
    ): (
        'the test imports dev_lab.dev._walls_text inside '
        'test_a_missing_body_file_names_the_stdin_door_on_a_door_line, after its environment and monkeypatches '
        'are in place'
    ),
    (
        'tests/test_dev_forgeadmission.py',
        'E731',
        "base = lambda: frozenset({'::family::NO-CJK', 'ruff'})",
    ): 'a one-line stub handed to the code under test; a def adds a name and no meaning',
    (
        'tests/test_dev_forgeadmission.py',
        'E731',
        "gap = lambda: 'the forge tests/<part> verdict at head bbbbbbbbbbbb does not stand: MISSING'",
    ): 'a one-line stub handed to the code under test; a def adds a name and no meaning',
    (
        'tests/test_dev_forgeadmission.py',
        'E731',
        "gap = lambda: 'the forge tests/<part> verdict does not stand'",
    ): 'a one-line stub handed to the code under test; a def adds a name and no meaning',
    (
        'tests/test_dev_forgeadmission.py',
        'PLC0415',
        'from dataclasses import replace',
    ): (
        'the test imports dataclasses inside '
        'test_only_the_producers_own_branch_and_title_count_as_the_rolling_relock, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_forgeadmission.py',
        'PLC0415',
        'from dev_lab.dev._forge_records import PullRequest',
    ): (
        'the test imports dev_lab.dev._forge_records inside '
        'test_only_the_producers_own_branch_and_title_count_as_the_rolling_relock, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_forgeadmission.py',
        'PLC0415',
        'from dev_lab.dev.relock import BRANCH, TITLE',
    ): (
        'the test imports dev_lab.dev.relock inside '
        'test_only_the_producers_own_branch_and_title_count_as_the_rolling_relock, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_forgebreakglass.py',
        'PLC0415',
        'from _forge_state import StateForge',
    ): 'the stateful forge, read by this test alone',
    (
        'tests/test_dev_forgebreakglass.py',
        'PLC0415',
        'from dev_lab.dev.forgepause import RESUME_DOOR, pause, paused, resume',
    ): (
        'the test imports dev_lab.dev.forgepause inside '
        'test_a_merge_is_refused_before_sending_while_landing_is_paused, after its environment and monkeypatches '
        'are in place'
    ),
    (
        'tests/test_dev_forgefeed.py',
        'arg-type',
        'super().__init__(rows, **kwargs)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgefeedstatus.py',
        'PLC0415',
        'from dev_lab.dev.forgefeedstatus import kit_fault',
    ): (
        'the test imports dev_lab.dev.forgefeedstatus inside '
        'test_a_kit_that_cannot_import_the_hearer_says_so_with_its_door, after its environment and monkeypatches '
        'are in place'
    ),
    (
        'tests/test_dev_forgehosts_held_live.py',
        'arg-type',
        "fits, why = room([HostCard('c/b', 'u', 'linux', TICKED)], declared, NOW, roles=Roles({}))",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgemerge.py',
        'PLC0415',
        'from dev_lab.dev.forgemergewaits import inherited_parts',
    ): (
        'the test imports dev_lab.dev.forgemergewaits inside '
        'test_a_red_part_failing_only_where_its_base_fails_is_inherited_and_waits_on_nothing, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_forgereopen.py',
        'arg-type',
        "assert forgepr.reopen(client, 705, 'closed by a wrong fold', pull=False) == 'issue 705'",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgereopen.py',
        'arg-type',
        "forgepr.reopen(client, 1, '  ', pull=False)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgereopen.py',
        'arg-type',
        "forgepr.reopen(client, 2340, 'a stack base, not a copy', pull=True)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        'assert forgerequesthost.answer_malformed(object(), [free], upsert=upsert) == []',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        "assert remind(_Commenter(), [_waiting(0)], hours=6.0, host='G') == []",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        "assert remind(forge, [_waiting(9)], hours=6.0, host='G', cause=cause) == []",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        'said = forgerequesthost.answer_malformed(object(), [free], upsert=upsert)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        "said = remind(forge, [_waiting(9)], hours=6.0, host='G', cause=cause)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest.py',
        'arg-type',
        "status_post(client, 'a' * 40, context=request_context(TESTS), state='pending', description=line)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequest_issue.py',
        'arg-type',
        'forgepublish.publish(tmp_path, NoIssues(), forgerequest.TESTS, SHA)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        'again = carry_requests(forge, pull, OLD)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        "assert carry_requests(forge, pull, '') == [], 'a head never seen before carries nothing'",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        "assert carry_requests(forge, pull, NEW) == [], 'an unmoved head carries nothing'",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        "assert expire(forge, OLD, status_history(forge, OLD), NOW) == [], 'settled once'",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        'latest = {one.context: one for one in status_list(forge, OLD)}',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        'lines = carry_requests(forge, pull, OLD)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        'lines = expire(forge, OLD, status_history(forge, OLD), NOW)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgerequestreap.py',
        'arg-type',
        'status_post(forge, sha, context=request_context(producer), state=state, description=said)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgeretry.py',
        'PLC0415',
        'from dev_lab.dev import forgecli',
    ): (
        'the test imports dev_lab.dev inside '
        'test_every_forge_verb_turns_a_rate_limit_into_a_named_refusal_never_a_traceback, after its environment '
        'and monkeypatches are in place'
    ),
    (
        'tests/test_dev_forgeunit.py',
        'arg-type',
        "keyed = UnitJob.of(kw['paths']).unit_hash[:16]",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forgeunit.py',
        'arg-type',
        "published.append((producer, sha, kw['paths']))",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_forum.py',
        'ANN401',
        'def call(self, method: str, path: str, body: object = None) -> Any:',
    ): "a recording test double forwards whatever the wrapped call returns; its type is the real callee's",
    (
        'tests/test_dev_frozen.py',
        'PLC0415',
        'from dev_lab.dev import _frozen_since',
    ): (
        'the test imports dev_lab.dev inside '
        'test_a_git_timeout_is_a_named_refusal_with_its_door_never_a_traceback, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_frozen.py',
        'arg-type',
        'credential = json.loads(_credential(frozen.subject(_REPO, freeze), **kwargs))',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_frozen_forum.py',
        'PLC0415',
        'from dev_lab.dev import taskledger',
    ): "the fixture's patched ledger",
    (
        'tests/test_dev_frozen_forum.py',
        'S607',
        "['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args],",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_frozen_promotion.py',
        'arg-type',
        'assert forgelanding.breakglass_landing(repo, object(), pull) == []',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_frozen_promotion.py',
        'arg-type',
        'found = integrate.decide(repo, object(), Policy(integration=_INTEGRATION), tip)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev import famfiles',
    ): (
        'the test imports dev_lab.dev inside '
        'test_a_relock_across_the_format_change_converts_the_legacy_receipt_and_it_passes, after its environment '
        'and monkeypatches are in place'
    ),
    (
        'tests/test_dev_frozen_receipts.py',
        'PLC0415',
        'from dev_lab.dev.layout import judge',
    ): (
        'the test imports dev_lab.dev.layout inside test_what_the_door_writes_passes_declared_layout, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_frozen_receipts.py',
        'S607',
        "['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args],",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_githooks_borrowed.py',
        'PLC0415',
        'from dev_lab.dev import lockpins',
    ): (
        'the test imports dev_lab.dev inside test_a_borrowed_kit_behind_the_targets_lock_launches_no_bootstrap, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_hpcaccount_fleet.py',
        'PLC0415',
        'from dev_lab.dev.forgealarm import RUN, Alarm',
    ): 'local to the one test that needs it',
    (
        'tests/test_dev_increment.py',
        'E731',
        'judge = lambda sha: increment.Verdict(Conclusion.PASS if sha in passing else Conclusion.INCONCLUSIVE)',
    ): 'a one-line stub handed to the code under test; a def adds a name and no meaning',
    (
        'tests/test_dev_increment.py',
        'arg-type',
        'assert increment.base_of(tmp_path, None, head, judge=judge) == tip',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_increment.py',
        'arg-type',
        'assert increment.base_of(tmp_path, None, head, judge=lambda _: increment.Verdict(Conclusion.FAIL)) is None',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_increment.py',
        'arg-type',
        "assert scoped_files(tmp_path, SimpleNamespace(sha=tip, base='', scope='full')) is None",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_increment.py',
        'arg-type',
        "assert scoped_files(tmp_path, run) == frozenset({'tests/test_a.py'})",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_increment.py',
        'union-attr',
        "assert parsed(CommitStatus(context='tests/base', state='success', description=plain, url='')).base == ''",
    ): 'the test asserts on a value the line before proves present; a None here is the failure the assert reports',
    (
        'tests/test_dev_indextree.py',
        'S607',
        "done = subprocess.run(['git', *args], cwd=root, capture_output=True, text=True, encoding='utf-8', check=True)",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_indextree.py',
        'S607',
        "subprocess.run(['git', 'commit', '-q', '--no-edit', '-a'], cwd=merging, env=env, check=True)",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_indextree.py',
        'S607',
        "subprocess.run(['git', 'merge', '-q', 'theirs'], cwd=merging, capture_output=True, check=False)",
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_dev_ir_constraints_generated.py',
        'PLR0124',
        "if field == 'grid' or bad != bad:",
    ): 'NaN is the one value unequal to itself',
    (
        'tests/test_dev_ir_constraints_generated.py',
        'attr-defined',
        'row.from_json(raw)',
    ): 'the attribute exists on the generated or runtime object; the static type does not declare it',
    (
        'tests/test_dev_ir_constraints_generated.py',
        'attr-defined',
        'valid = json.loads(_build(row, VALID).to_json())',
    ): 'the attribute exists on the generated or runtime object; the static type does not declare it',
    (
        'tests/test_dev_kit_lag_said.py',
        'arg-type',
        'forgefeed.poll_once(clients=lambda _f: None, now=100.0)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_kit_lag_said.py',
        'arg-type',
        'said = forgefeedstatus.status(None, clients=lambda _f: None, forges=[], pending=lambda _s: [], now=now)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_machinereclaim.py',
        'PLC0415',
        'from dev_lab.dev import reclaim',
    ): (
        'the test imports dev_lab.dev inside test_an_unchanged_unlanded_tree_is_not_judged_landed_again, after '
        'its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_machinereclaim.py',
        'arg-type',
        'return real(tree, *args)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_memoryadds.py',
        'ANN401',
        'def slow(command: list[str], **kwargs: Any) -> Any:',
    ): 'a spy forwards launch.run verbatim',
    (
        'tests/test_dev_memoryadds.py',
        'ANN401',
        'def spy(command: list[str], **kwargs: Any) -> Any:',
    ): 'a spy forwards launch.run verbatim',
    (
        'tests/test_dev_mergeaudit.py',
        'ANN401',
        'def flaky(argv: list[str], **kwargs: Any) -> Any:',
    ): 'subprocess keywords, passed through',
    (
        'tests/test_dev_mergeresolution.py',
        'PLC0415',
        'from dev_lab.dev import netverb',
    ): 'the summarizer whose filter this pins',
    (
        'tests/test_dev_nativelane.py',
        'PLC0415',
        'from dev_lab.dev import hostclass, native_session',
    ): (
        'the test imports dev_lab.dev inside '
        'test_a_light_host_holds_the_native_back_before_the_box_claim_and_names_the_forge_door, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_nativeprebuilt.py',
        'PLC0415',
        'from dev_lab.dev import checkoutfollow',
    ): (
        'the test imports dev_lab.dev inside test_publication_is_due_after_a_native_pass_at_the_integration_tip, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_netverb_push_timeout.py',
        'arg-type',
        "raise subprocess.TimeoutExpired(argv, float(kwargs['timeout']))",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_nobackup.py',
        'PLC0415',
        'from dev_lab.dev import _deny_nobackup_row',
    ): (
        'the test imports dev_lab.dev inside test_a_worktree_named_with_scratch_in_it_is_not_a_scratch_root, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_nobackup.py',
        'PLC0415',
        'import re',
    ): 'the test imports re inside itself, after its environment and monkeypatches are in place',
    (
        'tests/test_dev_openfix.py',
        'arg-type',
        "return openfix.task_line(Path(), slug, integration='integrate/main', client=object, **kw)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_reap.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.transport import DEPLOY_S',
    ): 'the bound the row must sit past',
    (
        'tests/test_dev_relock.py',
        'PLC0415',
        'from dev_lab.dev.netverb import Attempt, Diagnosis, Report',
    ): (
        'the test imports dev_lab.dev.netverb inside _ls_remote_saying, after its environment and monkeypatches '
        'are in place'
    ),
    (
        'tests/test_dev_relock.py',
        'PLC0415',
        'import inspect',
    ): (
        'the test imports inspect inside test_the_carry_defaults_to_the_lock_only_writer_and_renderer, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_repomaint.py',
        'arg-type',
        'return real(argv, **kwargs)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_scratchcensus.py',
        'E731',
        'deliver = lambda session, line: said.append((session, line))',
    ): 'a one-line stub handed to the code under test; a def adds a name and no meaning',
    (
        'tests/test_dev_scratchrecords.py',
        'PLC0415',
        'from dev_lab.dev._deny_report_row import REPORTS_LIVE_IN_MEMORY',
    ): (
        'the test imports dev_lab.dev._deny_report_row inside '
        'test_every_write_refusal_a_forge_body_file_meets_names_the_stdin_door, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_scratchrecords.py',
        'PLC0415',
        'from dev_lab.dev._deny_writeroots_row import WRITES_STAY_IN_THE_TREE',
    ): (
        'the test imports dev_lab.dev._deny_writeroots_row inside '
        'test_every_write_refusal_a_forge_body_file_meets_names_the_stdin_door, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_sshhold.py',
        'PLC0415',
        'from dev_lab.dev import sshhold',
    ): 'the test imports dev_lab.dev inside itself, after its environment and monkeypatches are in place',
    (
        'tests/test_dev_sshhold.py',
        'PLC0415',
        'from dev_lab.ops.installunits import RELOCK_NOW, UPGRADE_NOW',
    ): (
        'the test imports dev_lab.ops.installunits inside '
        'test_a_run_refused_by_sudo_or_polkit_names_the_allowed_systemctl_forms, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_task_lock_names_its_holder.py',
        'union-attr',
        'assert _task_lock.read(lock).pid == os.getpid()',
    ): 'the test asserts on a value the line before proves present; a None here is the failure the assert reports',
    (
        'tests/test_dev_task_publish.py',
        'PLC0415',
        'from dev_lab.dev import forge',
    ): (
        'the test imports dev_lab.dev inside '
        'test_the_queue_fetch_reads_only_matching_heads_and_skips_the_fetch_when_nothing_moved, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_task_publish.py',
        'PLC0415',
        'from dev_lab.dev._frozen_since import ledger_journal',
    ): (
        'the test imports dev_lab.dev._frozen_since inside '
        'test_the_frozen_rows_journal_read_targets_the_ledger_under_a_hook_git_dir, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_task_publish.py',
        'PLC0415',
        'import sys',
    ): (
        'the test imports sys inside test_a_hung_local_git_is_refused_at_its_bound_naming_cause_and_door, after '
        'its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_task_publish.py',
        'arg-type',
        'return real(argv, **kw)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_task_publish.py',
        'operator',
        "assert 'core.editor=true' in seen['argv']",
    ): 'the recorded argv is a list at runtime; the spy dict is typed loosely',
    (
        'tests/test_dev_taskbacklog.py',
        'PLC0415',
        'from dev_lab.dev import hostclass, native_session',
    ): 'the test imports dev_lab.dev inside _light_here, after its environment and monkeypatches are in place',
    (
        'tests/test_dev_taskbatch.py',
        'PLC0415',
        'from dev_lab.dev import allocation',
    ): (
        'the test imports dev_lab.dev inside test_an_allocation_lands_in_task_md_only_through_the_users_grant, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_taskbatch.py',
        'arg-type',
        'return real(slug, *args, **kwargs)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_taskclaim.py',
        'PLC0415',
        'from dev_lab.dev import task',
    ): (
        'the test imports dev_lab.dev inside test_source_only_is_not_silently_ignored_by_other_task_verbs, after '
        'its environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_taskclaim.py',
        'arg-type',
        "raise subprocess.TimeoutExpired(cmd, float(kwargs['timeout']))",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_taskclaim.py',
        'arg-type',
        'return real(argv, **kwargs)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_taskmodules.py',
        'union-attr',
        "assert taskmodules.module_owner(tasks, 'src/pkg/models/materials').task == 'models'",
    ): 'the test asserts on a value the line before proves present; a None here is the failure the assert reports',
    (
        'tests/test_dev_typecheck.py',
        'PLC0415',
        'import subprocess',
    ): (
        'the test imports subprocess inside test_a_crashed_pyright_shows_its_stderr_cause_and_door, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_dev_venvshare.py',
        'PLC0415',
        'from dev_lab.dev import buildidentity, dep',
    ): (
        'the test imports dev_lab.dev inside '
        'test_the_native_build_installs_only_the_natives_editable_from_this_source, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_dev_verify_says_refused.py',
        'arg-type',
        "code, lines = verify._judge(tmp_path, ('t.py',), None, tmp_path / 'c', wait_s=60.0, post=None)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_dev_vocabularies.py',
        'ANN401',
        'def counted(*args: Any, **kwargs: Any) -> Any:',
    ): "subprocess.run's own signature",
    (
        'tests/test_dev_worktreeunbare.py',
        'S607',
        (
            "return subprocess.run(['git', '-C', str(cwd), *args], capture_output=True, text=True, "
            "encoding='utf-8', check=False)"
        ),
    ): "a fixture repo's git on PATH, as every git-initialized fixture here",
    (
        'tests/test_forgelabels_one_labeled_issue.py',
        'arg-type',
        "assert labeled_issues(client, 'board') == (705, 706)",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_hpc_deploy_checkout_converges.py',
        'FBT001',
        'alive: bool,',
    ): 'a parametrized row',
    (
        'tests/test_hpc_deploy_checkout_converges.py',
        'arg-type',
        'return real(self, what, argv, **kw)',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_hpc_tick_light_load.py',
        'ANN202',
        'def _clock(*readings: float):',
    ): 'a fake perf_counter',
    (
        'tests/test_hpc_tick_light_load.py',
        'arg-type',
        "machine.write_text(spec.render(spec.parse({'deploy': _DEPLOY}, tmp_path)), encoding='utf-8')",
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_ops_breakglass.py',
        'PLC0415',
        'from dev_lab.ops import relockwatch',
    ): 'the watch the tick runs',
    (
        'tests/test_ops_breakglass.py',
        'no-cover',
        'yield',
    ): 'the fixture teardown after yield runs only when the test body completes',
    (
        'tests/test_ops_breakglass_record.py',
        'method-assign',
        'host.forge.comment = failing',
    ): 'the test replaces one method of a real object with a recording stub',
    (
        'tests/test_ops_consent_code_first.py',
        'PLC0415',
        'from dev_lab.ops.consent import __main__ as cli',
    ): 'the CLI under test',
    (
        'tests/test_ops_consent_code_first.py',
        'PLC0415',
        'from dev_lab.ops.consent import client',
    ): (
        'the test imports dev_lab.ops.consent inside test_a_non_console_stdin_is_not_interactive, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_ops_consent_code_first.py',
        'PLC0415',
        'from dev_lab.ops.consent.__main__ import main',
    ): 'the CLI under test',
    (
        'tests/test_ops_consent_code_first.py',
        'PLC0415',
        'import argparse',
    ): (
        'the test imports argparse inside test_an_explicit_code_from_is_read_even_when_stdin_claims_a_terminal, '
        'after its environment and monkeypatches are in place'
    ),
    (
        'tests/test_ops_relock.py',
        'PLC0415',
        'from _roles_fixtures import _SEATS_FAMILY',
    ): (
        'the test imports _roles_fixtures inside '
        'test_a_relock_render_reads_the_ops_family_layer_with_no_machine_file, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_ops_relock.py',
        'PLC0415',
        'from dev_lab.dev.ciworkflows import workflows',
    ): (
        'the test imports dev_lab.dev.ciworkflows inside '
        'test_a_relock_render_reads_the_ops_family_layer_with_no_machine_file, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_ops_relock.py',
        'PLC0415',
        'from dev_lab.ops.config import load',
    ): (
        'the test imports dev_lab.ops.config inside test_the_duty_needs_the_promote_identity, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_ops_relock.py',
        'PLC0415',
        'from dev_lab.ops.relock import family_overlay',
    ): (
        'the test imports dev_lab.ops.relock inside '
        'test_a_relock_render_reads_the_ops_family_layer_with_no_machine_file, after its environment and '
        'monkeypatches are in place'
    ),
    (
        'tests/test_ops_statelock.py',
        'PLC0415',
        'from dev_lab.ops import statelock',
    ): (
        'the test imports dev_lab.ops inside test_a_record_whose_pid_is_gone_is_called_stale, after its '
        'environment and monkeypatches are in place'
    ),
    (
        'tests/test_ops_upgrade_migrates_the_box_ledger.py',
        'arg-type',
        'host,',
    ): (
        'a test double stands in for the typed collaborator (forge client, runner or record): not a subclass the '
        'type checker sees'
    ),
    (
        'tests/test_supervise_daemon.py',
        'assignment',
        'loop.notifier = sent',
    ): 'the test replaces one attribute of a real object with a recording stub',
    (
        'tests/test_supervise_daemon.py',
        'attr-defined',
        "assert 'lab_commons.box migrate' in notice.action",
    ): 'the attribute exists on the generated or runtime object; the static type does not declare it',
    (
        'src/dev_lab/dev/mail.py',
        'PLC0415',
        'from dev_lab.dev._forgefeed_hear import ledger_seats',
    ): 'the hearer imports this module at its top: a top-level import back is a cycle',
    (
        'src/dev_lab/ops/mailserve.py',
        'A002',
        'def log_message(self, format: str, *args: object) -> None:',
    ): "BaseHTTPRequestHandler.log_message's own signature: the override keeps the base's parameter name",
    (
        'src/dev_lab/ops/mailserve.py',
        'ARG002',
        'def log_message(self, format: str, *args: object) -> None:',
    ): 'the override silences the journal (no bodies, no tokens): it reads none of what the base passes',
    (
        'src/dev_lab/ops/mailserve.py',
        'BLE001',
        'except Exception as failed:',
    ): 'the server boundary: a down forge is logged and retried next period, never a dead mail server',
    (
        'tests/test_ops_mailserve.py',
        'A002',
        'def log_message(self, format: str, *args: object) -> None:',
    ): "BaseHTTPRequestHandler.log_message's own signature: the fake keeps the base's parameter name",
    (
        'tests/test_ops_mailserve.py',
        'S105',
        "token = 'tok-a'",
    ): "a fake client's token, one of the fake Gitea's TOKENS: no secret",
    (
        'tests/test_ops_mail_install.py',
        'S105',
        "self.token = 'tok'",
    ): "a fake client's token: no secret",
    (
        'src/dev_lab/dev/hookserve.py',
        'PLC0415',
        'from dev_lab.dev._hookservice import serve',
    ): 'the client verbs (start, session-start, health, stop) must not import http.server and the email '
    'package (0.6 s on a scanned box; test_the_client_verbs_import_no_http_machinery holds it), so only '
    'the serve verb loads the service',
    (
        'src/dev_lab/dev/_hookservice.py',
        'BLE001',
        'except Exception as crashed:',
    ): "the resident service answers every caller: one request's crash becomes a fail-closed deny for "
    'PreToolUse, never the death of the process every hook call goes through',
    (
        'src/dev_lab/dev/family/__init__.py',
        'PLC0415',
        'from lab_commons.hpc.declared import RetiredTable',
    ): 'the hook dispatcher imports family on every hook call; lab_commons.hpc costs 0.3 s and only a '
    "retired table's refusal needs it",
    (
        'src/dev_lab/dev/family/__init__.py',
        'PLC0415',
        'from lab_commons.hpc.declared import kit_tables',
    ): 'the same 0.3 s: declared_table, the per-hook-call reader, never pays it; only declared_in (a '
    'pyproject read) does',
    (
        'src/dev_lab/dev/hookdispatch.py',
        'PLC0415',
        'import traceback',
    ): 'the dispatcher runs per hook call under a five-second budget; traceback costs 0.2 s and is needed '
    'only when a handler crashed',
    (
        'src/dev_lab/dev/hookdispatch.py',
        'PLC0415',
        'from dev_lab.dev.disclosure import details_for as said',
    ): "only a detached hand-off names its details; the dispatcher's common path never loads disclosure",
    (
        'src/dev_lab/dev/hookdispatch.py',
        'PLC0415',
        'import ctypes',
    ): "ctypes lowers the background runner's priority on Windows; only the runner process loads it, never a hook call",
    (
        'src/dev_lab/dev/hookhandoff.py',
        'PLC0415',
        'from lab_commons.liveness import still_the_same_process',
    ): "the hook's common path (enqueue and read deferred answers) never checks a process; liveness loads "
    'only where a runner is judged',
    (
        'src/dev_lab/dev/hookhandoff.py',
        'PLC0415',
        'from dev_lab.dev.backgroundrun import detach_argv',
    ): 'backgroundrun costs 1 s of imports and is needed only when a job actually starts, not on every hook call',
    (
        'src/dev_lab/dev/hookhandoff.py',
        'PLC0415',
        'from lab_commons.liveness import creation_stamp',
    ): "the same: a process stamp is read only where a runner is started or judged, off the hook's common path",
    (
        'src/dev_lab/dev/storage.py',
        'PLC0415',
        'from lab_commons import objects as _objects',
    ): 'storage is imported by checkout on every hook call; lab_commons.objects costs 0.4 s and only the '
    'rclone render and a run store read it',
    (
        'src/dev_lab/dev/storage.py',
        'PLC0415',
        'from dev_lab.dev.hpcaccount.grantslice import read_machine',
    ): 'only the storage CLI reads the machine grant; the hpcaccount package is never paid by the library callers',
}

_NOQA = re.compile(r'\bnoqa\b\s*:?\s*([^#]*)')
_TYPE_IGNORE = re.compile(r'\btype\s*:\s*ignore\s*(?:\[([^\]]*)\])?')
_PRAGMA = re.compile(r'\bpragma\s*:\s*no\s+cover\b')
_RULE_CODE = re.compile(r'\b[A-Z]{1,6}[0-9]{3,4}\b')


def _codes(comment: str) -> tuple[str, ...]:
    """Every rule code a comment silences. A marker naming none silences EVERYTHING: ``...:ALL``."""
    out: list[str] = []
    noqa = _NOQA.search(comment)
    if noqa is not None:
        out.extend(_RULE_CODE.findall((noqa.group(1) or '').split('--')[0]) or ['noqa:ALL'])
    ignore = _TYPE_IGNORE.search(comment)
    if ignore is not None:
        out.extend(re.findall(r'[\w-]+', ignore.group(1) or '') or ['type-ignore:ALL'])
    if _PRAGMA.search(comment) is not None:
        out.append('no-cover')
    return tuple(out)


def python_sites(paths: tuple[Path, ...]) -> tuple[Site, ...]:
    """Every suppression in *paths*, read from real COMMENT tokens -- pure over its argument.

    Tokenized rather than grepped on purpose: a marker inside a string literal is data, not a
    suppression, and this module is itself inside the corpus it scans.
    """
    out: list[Site] = []
    for path in paths:
        text = path.read_text(encoding='utf-8')
        lines = text.splitlines()
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type != tokenize.COMMENT:
                continue
            codes = _codes(token.string)
            if not codes:
                continue
            anchor = lines[token.start[0] - 1][: token.start[1]].strip() or token.string.strip()
            out.extend((corpus_key(path), code, anchor) for code in codes)
    return tuple(out)


def pyproject_sites(pyproject: Path) -> tuple[Site, ...]:
    """Every per-file ``ruff`` ignore -- a suppression that appears in no Python file at all."""
    lint = tomllib.loads(pyproject.read_text(encoding='utf-8')).get('tool', {}).get('ruff', {}).get('lint', {})
    tables = (lint.get('per-file-ignores') or {}, lint.get('extend-per-file-ignores') or {})
    return tuple((corpus_key(pyproject), code, glob) for t in tables for glob, codes in t.items() for code in codes)


def undeclared_and_orphaned(sites: tuple[Site, ...], declared: dict[Site, str]) -> tuple[str, ...]:
    """BOTH SIDES OF THE RATCHET, plus the empty-reason refusal -- pure over its arguments."""
    live, pinned = set(sites), set(declared)
    problems = [
        f'UNDECLARED suppression {s} -- add it with the reason it is allowed to exist' for s in sorted(live - pinned)
    ]
    problems += [
        f'ORPHANED waiver {s} -- the suppression is gone; delete the entry in the same edit'
        for s in sorted(pinned - live)
    ]
    problems += [
        f'REASONLESS waiver {s} -- a bare entry says a suppression exists, not why it may'
        for s, why in sorted(declared.items())
        if not why.strip()
    ]
    return tuple(problems)


def subjects(sites: tuple[Site, ...], declared: dict[Site, str]) -> set[Site]:
    """The suppression tuples the ratchet's red names: undeclared, orphaned and reasonless."""
    return set(sites) ^ set(declared) | {site for site, why in declared.items() if not why.strip()}


def test_every_suppression_is_declared_and_every_declaration_is_used() -> None:
    """THE CHECK, over this repo's source, its suite and its ``pyproject.toml``."""
    source, suite = source_modules(), suite_modules()
    assert_floor(len(source), SOURCE_FLOOR, 'suppression (src)')
    assert_floor(len(suite), TEST_FLOOR, 'suppression (tests)')
    sites = python_sites(source + suite) + pyproject_sites(ROOT / 'pyproject.toml')
    problems = undeclared_and_orphaned(sites, ALLOWED)
    assert problems == (), (
        'the suppression ratchet moved:\n  ' + '\n  '.join(problems) + '\n' + subject_lines(subjects(sites, ALLOWED))
    )


def test_a_planted_suppression_and_a_planted_orphan_are_refused(tmp_path: Path) -> None:
    """THE PLANTED CONTROL, BOTH DIRECTIONS, through the REAL scanner, past a clean file."""
    marker = '# ' + 'noqa: F401'
    dirty = tmp_path / 'dirty.py'
    dirty.write_text(f'import os  {marker}\n', encoding='utf-8')
    quoted = tmp_path / 'quoted.py'
    quoted.write_text(f'MARKER = "{marker}"\n', encoding='utf-8')
    found = python_sites((dirty, quoted))
    assert found == (('dirty.py', 'F401', 'import os'),), f'the comment counts and the string literal does not: {found}'

    undeclared = undeclared_and_orphaned(found, {})
    assert any('UNDECLARED' in p for p in undeclared), undeclared

    orphaned = undeclared_and_orphaned((), {('gone.py', 'F401', 'import os'): 'stale'})
    assert any('ORPHANED' in p for p in orphaned), orphaned

    reasonless = undeclared_and_orphaned(found, {found[0]: '   '})
    assert any('REASONLESS' in p for p in reasonless), reasonless
    assert undeclared_and_orphaned(found, {found[0]: 'a real reason'}) == ()


def test_a_planted_per_file_ignore_and_a_planted_bare_marker_are_seen(tmp_path: Path) -> None:
    """The two hiding places a comment scan of ``src/`` alone would miss."""
    cfg = tmp_path / 'pyproject.toml'
    cfg.write_text('[tool.ruff.lint.per-file-ignores]\n"tests/*" = ["F401", "E501"]\n', encoding='utf-8')
    assert pyproject_sites(cfg) == (('pyproject.toml', 'F401', 'tests/*'), ('pyproject.toml', 'E501', 'tests/*'))
    live = pyproject_sites(ROOT / 'pyproject.toml')
    assert {glob for _, _, glob in live} == {'tests/**'}, f'a second per-file glob appeared: {live}'
    assert len(live) == 10, f'measured 2026-09-17, when the 58-selector set was adopted: {live}'

    bare = tmp_path / 'bare.py'
    bare.write_text(
        'x: int = "s"  # ' + 'type: ignore\ndef f():  # ' + 'pragma: no cover\n    ...\n',
        encoding='utf-8',
    )
    codes = {code for _, code, _ in python_sites((bare,))}
    assert codes == {'type-ignore:ALL', 'no-cover'}, codes


def test_the_suppression_red_names_each_moved_tuple_as_a_subject() -> None:
    """THE PLANTED CONTROL for the fingerprint: undeclared, orphaned and reasonless tuples are each a subject."""
    new, gone, bare, kept = ('a.py', 'F401', 'x'), ('b.py', 'E501', 'y'), ('c.py', 'S101', 'z'), ('d.py', 'D1', 'w')
    assert subjects_of(subject_lines(subjects((new, bare, kept), {gone: 'r', bare: ' ', kept: 'r'}))) == {
        str(new),
        str(gone),
        str(bare),
    }
    assert subjects((kept,), {kept: 'r'}) == set()
