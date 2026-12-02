// Run a Python module or script with THIS checkout's interpreter, on every platform.
// Launcher shipped by dev-lab: dev_lab.dev.agent_guard (a repo's own launcher at this path is kept).
//
// A bare `python` in a hook resolves through PATH, and on Windows that is the Microsoft Store
// alias. The interpreter is the project's own current environment (venv_resolver.js), or the main checkout's when a linked
// worktree has none. No interpreter: one line on stderr and exit 0 -- a hook that cannot run
// must not block the session it was meant to inform.
//
// A STALE VENV NAMES ITS FIX (every-wall-teaches, 2026-11-13): a hook module the venv's dev-lab predates fails
// `No module named dev_lab...`. When the installed dev-lab commit is not the one this checkout's uv.lock pins,
// that is ONE line naming both shas and the bootstrap door, one walls-ledger line (the shape of
// dev_lab.dev.walls.record -- the venv may not hold that module either), and exit 0. A venv carrying NO dev_lab
// (VENV-CARRIES-DEV-LAB, 2026-11-25) cannot run that door: it is named, and the bootstrap names an interpreter
// that carries dev_lab, run from the checkout.
//
// A HOOK THAT CANNOT START NEVER BLOCKS (dev-lab #639): a child's argparse usage exit (2 with `usage:` or
// `error: argument` / `invalid choice` / `unrecognized arguments`) or a missing module is a wiring fault, not a
// decision -- passed through, exit 2 blocked every prompt and looped every Stop. It becomes one line naming the fix
// and exit 0, whether or not the venv is behind its lock. A deliberate refusal (exit 2 naming its rule) still blocks.
//
// ITS OWN DEADLINE, AND IT OWNS ITS CHILD (2026-12-01: hooks the harness abandoned at its ceiling lived on for up to
// 26 h). The row passes `--deadline-s <s>` (dev_lab.dev.agent_wiring.HOOK_DEADLINE_S, below the harness ceiling).
// Every wait here is bounded by what is left of it, and at the deadline the child's WHOLE tree is killed (taskkill /T
// on Windows; on POSIX the child leads its own group), one line names why, and the launcher exits 0 -- the
// non-blocking answer a harness kill gives, with nothing left behind. The Python child carries the same deadline on
// its own, so a launcher killed hard still leaves a child that ends itself. A row without the flag is a stale render:
// one line names the reinstall door and the hook runs unbounded.
//
// ONE RESOLVER (dev-lab #641): the environment is venv_resolver.js's, installed beside this launcher. An upgrade
// publishes a new environment beside the live one, so a launch never waits for one and nothing is replayed here.
'use strict';
const { spawn, spawnSync, execFileSync } = require('child_process');
const crypto = require('crypto');
const fs = require('fs');
const path = require('path');
const { interpreter } = require('./venv_resolver.js');

// Facts are shared with Python and installed unchanged beside this launcher.
function nativeSession(env) {
  let catalog;
  try {
    catalog = JSON.parse(fs.readFileSync(path.join(__dirname, 'native_session.json'), 'utf8'));
    if (!Number.isInteger(catalog.max_length) || catalog.max_length <= 0 ||
        typeof catalog.punctuation !== 'string' || !Array.isArray(catalog.harnesses) ||
        !catalog.harnesses.length || !catalog.harnesses.every((row) =>
          typeof row.primary === 'string' && Array.isArray(row.auxiliary) &&
          row.auxiliary.every((field) => typeof field === 'string'))) throw new Error('schema');
  } catch {
    throw new Error('native session catalog is missing or invalid. Door: restore the declared dev-lab installation.');
  }
  const declared = catalog.harnesses.filter((row) =>
    [row.primary, ...row.auxiliary].some((field) => Object.hasOwn(env, field)));
  if (!declared.length) return '';
  if (declared.length !== 1) {
    throw new Error('ambiguous native session harnesses. Door: run from exactly one native agent harness.');
  }
  const primary = declared[0].primary;
  const value = env[primary];
  const chars = typeof value === 'string' ? Array.from(value) : [];
  if (!chars.length || chars.length > catalog.max_length || !chars.every((char) =>
      /^[\p{L}\p{N}]$/u.test(char) || catalog.punctuation.includes(char))) {
    throw new Error(`native session ${primary} is not a session id or is missing. Door: restore the native harness identity.`);
  }
  return value;
}

let session;
try {
  session = nativeSession(process.env);
} catch (failed) {
  process.stderr.write(`[hook] ${failed.message}\n`);
  process.exit(1);
}

const deadlineAt = process.argv[2] === '--deadline-s' ? Number(process.argv[3]) * 1000 : null;
const args = process.argv.slice(deadlineAt === null ? 2 : 4);
if (deadlineAt === null || !(deadlineAt > 0)) {
  process.stderr.write('[hook] this row names no --deadline-s: re-render it -- python -m dev_lab.dev.agent_guard --install\n');
}
// Milliseconds left before the deadline (counted from this process's start), at least 1; no deadline: 10 minutes.
function left() {
  return deadlineAt > 0 ? Math.max(1, Math.round(deadlineAt - process.uptime() * 1000)) : 600000;
}

// The main checkout is asked of git only when it is needed -- this checkout has no interpreter, or a fault names the
// bootstrap door (HOOK-UNDER-FIVE-SECONDS, D24): a git start on every hook cost ~80 ms of the event's five seconds.
const roots = [process.env.CLAUDE_PROJECT_DIR || process.cwd()];
function withMain() {
  try {
    const common = execFileSync('git', ['rev-parse', '--path-format=absolute', '--git-common-dir'], {
      cwd: roots[0],
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
      timeout: left(),
    }).trim();
    roots.push(path.dirname(common));
  } catch {}
  return roots;
}

const python = interpreter(roots[0]) || withMain().slice(1).map(interpreter).find(Boolean);
if (!python) {
  process.stderr.write(`[hook] skipped ${args.join(' ')}: no .venv interpreter\n`);
  process.exit(0);
}

// Kill `child`'s whole tree: taskkill /T walks it on Windows; on POSIX it leads its own process group.
function killTree(child) {
  if (child.exitCode !== null || child.signalCode !== null) return;
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { stdio: 'ignore', windowsHide: true, timeout: 10000 });
  } else {
    try { process.kill(-child.pid, 'SIGKILL'); } catch {}
  }
}

const child = spawn(python, args, { stdio: ['inherit', 'inherit', 'pipe'], detached: process.platform !== 'win32' });
const chunks = [];
child.stderr.on('data', (chunk) => chunks.push(chunk));
for (const signal of ['SIGTERM', 'SIGINT', 'SIGHUP']) process.on(signal, () => { killTree(child); process.exit(0); });
const timer = setTimeout(() => {
  killTree(child);
  process.stderr.write(`[hook] ${args.join(' ')} ended at its ${deadlineAt / 1000} s deadline (HOOK-UNDER-FIVE-SECONDS): ` +
    'its tree was stopped; the call goes through as a harness timeout would let it\n');
  process.exit(0);
}, left());
child.on('error', (failed) => settle(null, String(failed)));
child.on('close', (status) => settle(status, Buffer.concat(chunks).toString('utf8')));

function settle(status, stderr) {
clearTimeout(timer);
const fault = wiringFault(status, stderr);
if (!fault) {
  process.stderr.write(stderr);
  process.exit(status === null ? 1 : status);
}
const main = (roots.length > 1 ? roots : withMain())[roots.length - 1];
// VENV-CARRIES-DEV-LAB (2026-11-25): a venv with no dev_lab at all cannot run the bootstrap door it would be told to
// run, so the door names an interpreter that carries dev_lab (another checkout's on this path), run from `main`.
if (!carriesDevLab(python)) {
  const carrier = roots.map(interpreter).find((other) => other && other !== python && carriesDevLab(other));
  const bootstrap = `cd ${main} && ${carrier || '<an interpreter carrying dev_lab>'} -m dev_lab.dev.dep --bootstrap ${main}`;
  process.stderr.write(
    `[hook] VENV-CARRIES-DEV-LAB: ${python} carries no dev_lab at all, so ${args.join(' ')} could not start ` +
      `(${fault}); not a refusal, so it passed -- run: ${bootstrap}\n`,
  );
  recordWall(main, args, 'VENV-CARRIES-DEV-LAB');
  process.exit(0);
}
const behind = staleness(python);
const door = `${python} -m dev_lab.dev.dep --bootstrap ${main}`;
process.stderr.write(
  behind
    ? `[hook] ${fault} missing: installed dev-lab ${behind.installed.slice(0, 10)} is behind the lock's ` +
        `${behind.locked.slice(0, 10)} -- run: ${door} ` +
        `(it publishes a new environment beside this one; the next launch takes it)\n`
    :`[hook] ${args.join(' ')} could not start (${fault}); not a refusal, so it passed -- run: ${door} ` +
        `(if the installed dev-lab is current, the hook row names what dev-lab does not ship: re-render the wiring ` +
        `with ${python} -m dev_lab.dev.agent_guard --install)\n`,
);
if (behind) recordWall(main, args, 'VENV-FOLLOWS-THE-LOCK');
process.exit(0);
}

// Whether `python`'s environment has a dev-lab distribution installed at all (the question staleness() and the deny
// engine's carriesDevLab ask); a probe that cannot answer counts as carrying it, so the older lines still speak.
function carriesDevLab(python) {
  const probe = spawnSync(python, [
    '-c',
    'import importlib.metadata as m, sys\ntry: m.distribution("dev-lab")\nexcept m.PackageNotFoundError: sys.exit(3)',
  ], { timeout: left() });
  return probe.status !== 3;
}

// What kept the child from starting -- a missing module, any other ImportError (its own line, the real cause: #825), or
// argparse refusing its argv (exit 2 with its usage or an `error: argument` line) -- else null: a decision, passed
// through.
function wiringFault(status, text) {
  if (status === 0 || status === null) return null;
  const module = /No module named '?([\w.]+)/.exec(text);
  if (module) return module[1];
  const failed = /^ImportError: .+$/m.exec(text);
  if (failed) return failed[0];
  const usage = status === 2 && /^usage: |error: (?:argument |unrecognized arguments|the following arguments)/m;
  if (!usage || !usage.test(text)) return null;
  const verb = /(?:invalid choice|unrecognized arguments): '?([\w-]+)/.exec(text);
  return verb ? verb[1] : 'its arguments';
}

// {installed, locked}: the venv's dev-lab commit and the one uv.lock pins, when both are known and differ; else null.
function staleness(python) {
  let locked = '';
  for (const root of roots) {
    try {
      const lock = fs.readFileSync(path.join(root, 'uv.lock'), 'utf8');
      const pin = /\nname = "dev-lab"\r?\n(?:[^\n]+\n)*?source = \{ git = "[^"#]*#([0-9a-f]{7,40})"/.exec(`\n${lock}`);
      if (pin) {
        locked = pin[1];
        break;
      }
    } catch {}
  }
  if (!locked) return null;
  const probe = spawnSync(python, [
    '-c',
    [
      'import json, importlib.metadata as m',
      'try: d = m.distribution("dev-lab").read_text("direct_url.json")',
      'except Exception: d = None',
      'print(json.loads(d).get("vcs_info", {}).get("commit_id", "") if d else "")',
    ].join('\n'),
  ], { timeout: left() });
  const installed = probe.status === 0 ? probe.stdout.toString('utf8').trim() : '';
  return installed && installed !== locked ? { installed, locked } : null;
}

// One WALLS-ARE-RECORDED line in <main>/output/logs/<yy>/<mm>/<dd>/walls/walls.jsonl (local date, as datedlog).
function recordWall(root, argv, rule) {
  try {
    const now = new Date();
    const two = (n) => String(n).padStart(2, '0');
    const day = [two(now.getFullYear() % 100), two(now.getMonth() + 1), two(now.getDate())];
    const dir = path.join(root, 'output', 'logs', ...day, 'walls');
    fs.mkdirSync(dir, { recursive: true });
    const line = {
      command_sha256: crypto.createHash('sha256').update(argv.join(' ')).digest('hex').slice(0, 16),
      remedy_present: true,
      rule,
      session,
      ts: now.toISOString(),
    };
    fs.appendFileSync(path.join(dir, 'walls.jsonl'), `${JSON.stringify(line)}\n`);
  } catch {}
}
