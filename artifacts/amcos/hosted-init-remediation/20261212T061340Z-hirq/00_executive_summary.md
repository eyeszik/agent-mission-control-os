# HIRQ v1.0 — AMCOS_R3_HOSTED_INIT_REMEDIATION — executive summary

- Run id: `20261212T061340Z-hirq`.
- Baseline: master `4a27d8fc`. Commit `ed7f912d`, published after this report as PR #372 and merged as `cfa10379` (see `10_change_inventory_and_residual_risks.md`).
- Primary PR: #369 (head `2256389b`, left untouched).

**Terminal state: `BLOCKED_REQUIRES_OWNER_INPUT`.** Repository remediation is done and verified locally. The three hosted gates (B1 target identity, B2 backup, B3 owner approval) can only be closed by the owner.

| Area | Result |
| --- | --- |
| Codex P2 (scratch `--dsn` vs hosted `--target`) | FIXED in code and docs. Verified: 93/93 migration tests on PostgreSQL 16.15 |
| New P1: `assert_ephemeral` bypass via `?host=`/`?hostaddr=`/`service=`/`PG*` env | FIXED. Verified by regression tests |
| New P1: production psql template without `ON_ERROR_STOP` (fails open, exits 0) | FIXED in playbook §1, manifest §4, readiness §F. Proven in rehearsal |
| Migration integrity (22+22, sha256, order) | UNCHANGED against `sha256_manifest.json` |
| Data-effect count 13 vs 2 | RECONCILED: 2 is authoritative. The superseding record is in `05_migration_integrity.md`; the historical artifact is not rewritten |
| Independent rehearsal | PASS (PG 16.15; PG 17 was unavailable, see residual R1) |
| Seven verifier gates, compileall, ruff | PASS |
| CI on master `4a27d8fc` | 13/13 green (`Backend on PostgreSQL` finished success at 2026-12-12T06:33Z, after the report was written) |
| CI on the remediation, master `779a017b` (contains #372 and #375) | **13/13 green**, including Backend and Backend on PostgreSQL (verified 2026-12-17) |
| CI on PR #369 head | Only CodeQL ran, because the PR conflicts with master. Main CI: NOT_RUN |
| B1 target identity | BLOCKED: `get_project(wttopdrzbsevxggfoejm)` was refused (no permission) |
| B2 backup | BLOCKED: no read access to the target |
| B3 owner approval | REQUIRED. Fields left PENDING (non-delegable) |

At report time nothing was pushed, commented, resolved, merged or mutated. The later push and the merge of #372 were done on the owner's instruction. No production connection was opened.
