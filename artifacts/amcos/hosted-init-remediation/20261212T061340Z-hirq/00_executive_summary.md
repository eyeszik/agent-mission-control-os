# HIRQ v1.0 — AMCOS_R3_HOSTED_INIT_REMEDIATION — executive summary

- Run id: `20261212T061340Z-hirq`.
- Baseline: master `4a27d8fc`. Branch: `claude/beautiful-noether-9trfvk` (local commit only, not pushed).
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
| CI on master `4a27d8fc` | 12/13 green. `Backend on PostgreSQL` was in progress at inspection, so UNVERIFIED |
| CI on PR #369 head | Only CodeQL ran, because the PR conflicts with master. Main CI: NOT_RUN |
| B1 target identity | BLOCKED: `get_project(wttopdrzbsevxggfoejm)` was refused (no permission) |
| B2 backup | BLOCKED: no read access to the target |
| B3 owner approval | REQUIRED. Fields left PENDING (non-delegable) |

Nothing was pushed, commented, resolved, merged or mutated. No production connection was opened.
