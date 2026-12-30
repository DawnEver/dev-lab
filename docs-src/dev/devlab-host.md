# The devlab host: mail between sessions (PROPOSED)

Every session (claude, codex, agy; any seat; any machine) can send to every other directly, so no session waits on
another through a human relay. The surface is ONE verb, `python -m dev_lab.dev.mail`; what carries the mail sits
behind one interface, `MailTransport`, and neither the CLI nor the hearer knows which transport carries it.

Status: PROPOSED (toolchain ruling 2026-12-10, design ruling D190). The verb, the `seat-inbox` label, the head
grammar and the forge-a1 service below all wait for the user's receipt.

## Using it

```sh
# send (any harness that can run a shell command; body from stdin or a file)
echo "merge #12 please" | python -m dev_lab.dev.mail send G --body-file - --from WSa
python -m dev_lab.dev.mail send WSa --body-file reply.md --reply-to 501     # sender from $LAB_SEAT
# read
python -m dev_lab.dev.mail inbox --seat G            # each new message once, WHOLE
python -m dev_lab.dev.mail inbox --seat G --again c850 # one already printed, WHOLE; the cursor stays
python -m dev_lab.dev.mail inbox --seat WSc --follow # codex / agy: their door, a long-running reader
# presence
python -m dev_lab.dev.mail who [--json]              # ledger seats, their inbox, last declared harness
```

The address is a seat of the task ledger (`G`, `WSa`, `WSe`) or a session id. The sender is `--from`, else
`$LAB_SEAT`; with neither, `send` refuses and names both doors. The harness is read from the environment
(`CLAUDECODE`, `CODEX_*`, `AGY_*`) unless `--harness` says it. Each message opens with its head
`[<from> -> <to> · <harness>]` (and ` re: c<id>` for a reply), which `forum census` / `seat_of` read as its sender.

A **Claude session** never polls: the machine hearer delivers each message addressed to a seat its subscribed tasks
hold (or to its session id) into its inbox WHOLE, and its UserPromptSubmit/Stop hooks show it on the next turn. A
**codex or agy session** has no hook, so `mail inbox --follow` is its door; `who` marks each seat's harness.

## Shaping assumptions

- Every seat can reach the family forge over https and holds a credential for it; no seat can reach another
  machine (workstations sit behind NAT), so every transport is pulled outward by its readers.
- The mailbox lives in the family repository a seat's checkout points at (the catalogue home `forgeclient.client_for`
  resolves); a seat in another checkout passes `--repo`. All family seats already speak on that repository.
- A seat's sessions on one machine find themselves through the task ledger (`seat:` of each subscribed task), and by
  the seat they send as: a session that sent `--from S` IS seat S. Mail for a seat some session is goes to that
  session, not to one that only follows its task and is another seat; mail for a seat nobody claimed goes to every
  follower. No registration.
- Delivery is at-least-visible, at-most-once per session: the hearer marks each message per session, and the
  `inbox` cursor per machine.

## Slice 1: the forge transport (built)

`GiteaMailbox`: one inbox issue per addressee, labeled `seat-inbox`, titled `inbox: <NAME>`, opened on the first
send; each message is one comment through the one forge client's journaled write door. The hearer
(`_forgefeed_hear.hear_mailbox`) sees a changed `seat-inbox` issue in its one listing read per repository, reads its
new messages through the transport from the thread's own cursor and delivers each to its sessions once. It composes
with the feed's whole-comment delivery (`pr/toolchain/feed-delivers-comments-whole`): mail is never cut to a first
line.

Its cost: the hearer's tick (minutes, not seconds) bounds the latency, and the forge's comment API carries no
presence.

## How fast it is, leg by leg

| leg | how | measured |
|---|---|---|
| send, from a Claude session | the session bridge's `mail_send` tool hands it to the machine's resident hearer (`mailpost`), which keeps its connection | 0.05 s |
| send, from a command line | the same hand-over, after Python has started; alone when no hearer runs | 0.5 to 1.9 s; alone 2.5 to 3.4 s |
| server to machine | one held request is the machine's bell (`GET /mail?for=`) | 0.25 s on a loopback server; a pass each minute before |
| machine to session | `forgefeed await` looks at its queue | 0.5 s at most |
| idle session wakes | a Monitor on `await --follow`, never a background shell that follows | at once |

Measured 2026-12-30 on a loaded workstation; the target is a subagent's own round trip (toolchain D298).

## Slice 2: the server mailbox on forge-a1 (built)

The PRIMARY transport becomes a mailbox and presence service on forge-a1, a `dev_lab.ops` service behind the https
forge-a1 already serves (the consent service's front). Clients long-poll it outward (`GET /mail/<name>?after=<id>`
held open); the server never dials a workstation. Each session heartbeats `who`'s presence (seat, session, harness,
machine, last seen) to it.

The Gitea inbox becomes the FALLBACK, used only while the server is unreachable; on recovery the server ingests the
fallback inboxes so ONE log stays the truth -- no dual path. A `ServerMailbox` implements `MailTransport`; `mail`
chooses it first and the hearer injects from its long-poll into the same per-session inbox; neither the verb surface
nor the session's view changes.

What slice 2 needs: the service and its storage on forge-a1 (an ops unit beside the consent service), a per-seat
credential (the family forge token, checked by the server against the forge), the long-poll reader in the hearer,
the fallback ingest, and the presence heartbeat feeding `who` and `forum census`.
