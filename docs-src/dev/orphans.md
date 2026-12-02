# Killed runs and orphans

Stopping a wrapper does not stop the run: the test session and its workers survive, keep their memory and may
keep the box's CPU seat. Stop a run with `python -m dev_lab.dev.stoprun --pid <root pid>` (its whole tree,
children first), then list the processes again. Never age out or delete a lock whose holder is alive; end the
holder instead.

## What survives a stop

- A tool-level stop, a closed shell or a timeout on a pipeline ends the CONTROLLER and leaves every worker
  alive. The workers stop advancing but do not exit, and they keep their memory.
- That memory narrows every later run, because worker width is sized from available memory.
- A child reparented away from the root you swept is no longer under it: re-list after every sweep.

## The lock judges liveness, not age

- A lock file records the holder's pid, what it is doing and since when. A dead pid is not a holder, so a
  crashed run leaves at worst a stale file, never a blocked box.
- An orphaned controller that is alive and idle holds the lock legitimately and forever; every run then
  refuses naming it. The remedy is to end the orphan, never to steal the lock.

## What can reap

| tool | what it does |
|---|---|
| a tool-level stop, or closing the shell | ends the wrapper only |
| `python -m dev_lab.dev.stoprun --pid PID [--dry-run]` | stops one identified run and its subtree; refuses a pid that matches no run signature |
| a repo's reaper script | reaps orphans box-wide, and refuses while any live controller exists |
| `python -m dev_lab.dev.reap [--apply]` | lists the family's leaked processes (a hook, runner, ledger writer or `scratch/` monitor with a dead parent past its budget; an idle `claude --resume` session tree); `--apply` stops each whole tree. Never touches a live-parented, non-family or own-session process. Runs at session start |

- A reaper decides at the box level: a test process is an orphan only when no live controller is anywhere on
  the box. It refuses even over provable orphans while one is, because reaping a live run's workers voids
  someone's verdict.
- Run a reaper read-only first, then as a dry run, then for real.

## When the process census fails (Windows)

- A reaper needs every process WITH its command line. If the OS management repository cannot answer, there is
  no automatic reaping and every orphan needs a human.
- Diagnose by COUNT: a healthy repository holds roughly 1200 classes. A consistently EMPTY one passes the
  consistency check, so salvage and reset report success and change nothing.
- The fix is to recompile every definition file by hand, elevated, with the directory change and the pipeline
  on ONE line, so the compile cannot run in the wrong directory.

## The procedure after a kill

1. Count the interpreter processes on the box.
2. Run the reaper read-only. If it refuses, a live run exists: wait, or ask whose it is.
3. If it cannot enumerate the process table, fix the management repository first.
4. Stop orphans by root pid; re-list until none remain.
5. Bound every wait: an unbounded loop outlives the thing it waits for.

## Why a child now dies with its parent

- Every kit spawn goes through `lab_commons.launch`. On Windows the first spawn puts the process into a
  `KILL_ON_JOB_CLOSE` job: its descendants die when it ends, however it ends. On POSIX a `popen` child leads its
  own group, killed at exit and at `SIGTERM`/`SIGHUP`; a `SIGKILL` leaves it to the reaper.
- A child meant to outlive its parent passes `outlive=True`; the one-door architecture test refuses a hand-spelled
  `start_new_session`/`process_group`.
- A hook carries its own deadline (`agent_wiring.HOOK_DEADLINE_S`, below the harness ceiling): the node launcher,
  the deny engine and the Python dispatcher each stop their tree at it and exit 0 with one line naming why.

## Monitor loops

The harness's Monitor tool runs `timeout <N>m bash <script>`. When it expires it kills only `timeout`: on Windows
the shell and its `sleep` survive with no parent, one leaked loop per re-arm. That kill is the harness's and cannot
be fixed on our side. The script can be, so a monitor script:

1. ends itself BEFORE the outer timeout (a deadline a few minutes below it),
2. kills its own children on exit (`trap 'kill 0' EXIT`; a Python child started through `lab_commons.launch` dies
   with its parent on Windows by itself),
3. bounds every wait inside the loop (`timeout 60 <check>`), never an unbounded read, lock or network call,
4. lives under the repo's `scratch/`, so the reaper's `scratch-monitor` row finds any copy that still leaks.

```bash
#!/usr/bin/env bash
# Armed as: timeout 31m bash scratch/<name>/watch.sh -- it ends itself at 29 minutes.
trap 'kill 0' EXIT
end=$((SECONDS + 29 * 60))
while [ "$SECONDS" -lt "$end" ]; do
  timeout 60 python -m <a family door> --json || true   # each check bounded
  sleep 30 & wait $!                                    # a sleep the trap can kill
done
```

The reaper (`python -m dev_lab.dev.reap`) lists a loop left over anyway and stops it with `--apply`.
