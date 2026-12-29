"""THE REDS OF A RUN STILL IN FLIGHT: ``look reds <sha> <part>`` -- what its finished tests already say.

A run publishes its record once, when its last task ends. Measured 2026-12-23: one of twelve tasks ran for hours while
the others had ended after minutes, and no read could show a single red of theirs. Every test writes its line the
moment it ends (``lab_commons.hpc.pytest_item``), into one stream file per round under ``<root>/runs/<sha>``, so the
answer is on disk: this read folds the rounds, a later verdict over an earlier one and a verdict over a killed test.

It prints counts, then one JSON line per red that no expectation meets (``id`` and the cell as recorded, its error
text included), then each test the newest round planned that has no verdict (a test not run must never read as green),
then each that began there and has no line: what runs now, or what its task was killed in. Under one that keeps its
output in the tree (a cargo item) stand its test binaries, each with its result, and the tests that run long.

With a third word, ``look reds <sha> <part> <word>``, it prints instead every line holding that word, whatever its
status: what an expected failure or a pass said (its counted status is ``as``). Measured 2026-12-26: whether 340
expected failures hid a difference between two systems could be read nowhere until the run was published. Such a line
also says what the test took: its seconds (``s``) and the peak memory of the process it ran in (``peak_mb``, shared by
the ``beside`` other tests of that process). Measured 2026-12-29: whether a head needed more memory than the one before
it could be read nowhere once that one's record was gone.

An expected failure is counted by the class it raised, where the record names it: the repo's own word for what it knows
of. Until 2026-12-27 all were called declared gaps, and 143 of 295 were walls that no case had registered.
"""

from __future__ import annotations

import re
import shlex
from typing import Final

__all__ = ['FOLD', 'reds_command']

_SHA: Final = re.compile(r'[0-9a-f]{40}')
_PART: Final = re.compile(r'[a-z][a-z0-9-]*')

#: Run by the account's own ``python3``, whatever its version: standard library, no newer syntax.
FOLD: Final = r"""
import glob, json, os, re, sys
top, part = sys.argv[1:3]
word = " ".join(sys.argv[3:])
decided = ("ok", "rejected", "not_applicable")
worst = {"rejected": 0, "error": 1, "timeout": 2}
files = [f for d in ("tree/.lab-ci", part) for f in glob.glob(os.path.join(top, d, "**", "*.jsonl"), recursive=True)]
kept, last = {}, []
for name in sorted(files, key=os.path.getmtime):
    items = {}
    for raw in open(name, encoding="utf-8", errors="replace"):
        try:
            line = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(line, dict) or "item" not in line:
            continue
        if "begin" in line:
            items[line["item"]] = {"cells": {}, "open": None}
            continue
        item = items.setdefault(line["item"], {"cells": {}, "open": None})
        if "done" in line:
            item["peak"] = line.get("peak_mb")
        elif "start" in line:
            item["open"] = line["start"]
        elif "id" in line and "status" in line:
            held = item["cells"].get(line["id"])
            if held is None or worst.get(line["status"], 9) < worst.get(held["status"], 9):
                item["cells"][line["id"]] = line
    if not items:
        continue
    last = [i["open"] for i in items.values() if i["open"] and i["open"] not in i["cells"]]
    for item in items.values():
        for node, line in item["cells"].items():
            line.update(peak_mb=item.get("peak"), beside=len(item["cells"]) - 1)
            if node not in kept or line["status"] in decided or kept[node]["status"] not in decided:
                kept[node] = line
count = {}
for line in kept.values():
    said = line.get("expectation") or {}
    line["as"] = line["status"]
    if said.get("status") == line["status"]:
        line["as"] = "expected failure" + (": " + said["raised"] if said.get("raised") else "")
    count[line["as"]] = count.get(line["as"], 0) + 1
print("== %d stream file(s); tests with a line: %s" % (len(files), json.dumps(count, sort_keys=True)))
if word:
    said = [{k: v for k, v in kept[node].items() if k != "item"} for node in sorted(kept)]
    said = [text for text in (json.dumps(line, sort_keys=True) for line in said) if word in text]
    print("== lines holding %r: %d" % (word, len(said)))
    print("\n".join(said))
    sys.exit()
for node in sorted(kept):
    line = kept[node]
    if line["as"] not in ("ok", "not_applicable", "unavailable") and not line["as"].startswith("expected failure"):
        print(json.dumps({k: v for k, v in line.items() if k not in ("item", "s", "as", "peak_mb", "beside")},
                         sort_keys=True))
try:
    state = json.load(open(os.path.join(top, part, "state.json"), encoding="utf-8"))
except (OSError, ValueError):
    state = {}
flights = list(state.get("lagging", ())) + [state.get("current") or {}]
owed = {node for flight in flights for item in flight.get("items", ()) for node in item["ids"]}
owed = sorted(node for node in owed if node not in kept or kept[node]["status"] not in decided)
print("== planned in the newest round, no verdict: %d" % len(owed))
for node in owed:
    print(node)
print("== began in the newest round, no line yet")
for node in sorted(set(last) | {node for node in owed if " " in node}):  # a command writes no start line
    print(node)
    try:
        log = os.path.join(top, "tree", ".lab-ci", re.sub("[^A-Za-z0-9]+", "-", node).strip("-") + ".log")
        said = open(log, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        continue
    slow = [text.split()[1] for text in said if text.endswith("has been running for over 60 seconds")]
    ended = {text.split()[1] for text in said if text.startswith("test ") and " ... " in text}
    for text in said:
        if text.lstrip().startswith(("Running ", "Doc-tests ")) or text.startswith("test result:"):
            print("  " + text.strip()[:200])
    print("  over 60 s and not ended: " + (", ".join(sorted(set(slow) - ended)) or "none"))
    print("  last line: " + (said[-1][:200] if said else ""))
"""


def reds_command(arg: str, root: str) -> str:
    """The read of *arg* (``<40-hex sha> <part> [<word>]``): what a run's tests have written so far under *root*.

    Raises:
        ValueError: not one full sha and one part name -- named, nothing run.

    """
    sha, part, word = (*arg.split(' ', 2), '', '')[:3]
    if not (_SHA.fullmatch(sha) and _PART.fullmatch(part)):
        msg = f'look: reds takes one full commit sha and one part (reds <sha> base [<word>]), not {arg!r}'
        raise ValueError(msg)
    top = shlex.quote(f'{root}/runs/{sha}')
    return (
        f'[ -d {top} ] || {{ echo "no run of {sha} here (look ... runs lists them)"; exit 0; }}; '
        f'python3 -c {shlex.quote(FOLD)} {top} {part} {shlex.quote(word) if word else ""}'.rstrip()
    )


# ORIGINAL: 2026-12-23, a run whose last task held every other task's result back for hours
__provenance__ = ('original',)
