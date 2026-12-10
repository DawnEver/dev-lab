---
name: toolchain-gaps
description: Toolchain gaps, full list of 2026-12-09 (ledger lag, walls, HPC tools, landing, PROPOSED, hosts-config)
---
# Toolchain gaps, 2026-12-09 (G-toolchain)

Source: the toolchain task ledger (`python -m dev_lab.dev.task show toolchain`), dev-lab/lab-commons open PRs and issues.

Ledger lag: O27, O41, O45 (local phases), O50, O60 are merged in dev-lab but still open in the ledger; the ledger reports
the authority 1fb4c120b2b0 missing from its history.

Still open: walls without a door (#1801, #1802, #1805, #1737, #1703, O63/#1660, O64); HPC tools (#1817, #1748/lab-commons
#344, #1739, #1734, the wrong "connect the VPN" cause); forge/landing (#1663, #1662/#1719, #1455, stale #1580-#1589,
#1713 relock, O51); PROPOSED to forum (#1452, #1456, #1481, #1485, #1539, #1690, #1718, #1725, devlab-host #1779-#1793);
ruled PR dispositions (close #1416 #1692 #1688 #1341 #1641, trim #1681, redo #1333); O54 provenance, O56 old-repo
handover (on the one box holding it), D79 6c/6d, irschema validator generation, FAMILY-KEY steps 2-3, pre-existing red tests, pyright ops 381/378;
hosts-config #44/#145/#82 and six UNMEASURED rows; Ada-gated CI resume, deploys, full forge test.
