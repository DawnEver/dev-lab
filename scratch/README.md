# scratch

The one place an agent may leave a one-off: an experiment, probe or verification. It is visible to
`git status` on purpose, and nothing here but this README is ever committed
(SCRATCH-IS-NEVER-COMMITTED, `dev_lab.dev.scratch`).

Every one-off leaves by one of two exits:

1. **Promote** it into `src/` with tests, when it is useful.
2. **Delete** it, when it is not: `python -m dev_lab.dev.scratch discard <path> --as <reason>`.

A finding it produced goes to memory as numbers. `scripts/` is not an exit: it holds dev mechanisms
only. `python -m dev_lab.dev.scratch list` lists what is here, oldest first; `python -m dev_lab.dev.scratch discard <NAME> --as <reason>` deletes ONE untracked entry, naming why (`--as` without a reason lists the reasons); another live session's entry, or one not this session's touched in the last 30 min, is refused naming its owner.
