# Gates G0–G10

| Gate | Meaning | Status |
| --- | --- | --- |
| G0 | Preflight, capabilities established | PASS |
| G1 | Master and PR #369 state reconciled | PASS (PR superseded except the owner_approval delta) |
| G2 | Codex P2 remediated in code and docs | PASS (verified locally) |
| G3 | Regression tests | PASS (93/93; password-auth failure substituted, see 03) |
| G4 | Migration integrity and data-effect reconciliation | PASS (unchanged; 2 authoritative, superseding record) |
| G5 | Independent rehearsal A–G | PASS on PG 16.15 (PG 17 parity UNVERIFIED) |
| G6 | Runner failure semantics | PASS for the docs fix (`ON_ERROR_STOP`); exclusivity and receipts are procedural only (F6) |
| G7 | CI | PASS: master `779a017b` (contains the remediation) 13/13 green, including Backend and Backend on PostgreSQL. #372's own PR run was cancelled at merge |
| G8 | B1 target identity | BLOCKED (owner) |
| G9 | B2 backup | BLOCKED (owner) |
| G10 | B3 owner approval | REQUIRED (owner; fields PENDING) |
