# Change inventory and residual risks

## Change inventory

Commit `ed7f912d` (parent master `4a27d8fc`). After the report, on the owner's instruction, it was pushed as `claude/hirq-hosted-init-remediation-179718934117477` (a force-push to restart `claude/beautiful-noether-9trfvk` was refused) and opened as PR #372. The owner merged it into master on 2026-12-13 as `cfa10379`.

| File | Change |
| --- | --- |
| `scripts/db_migrations.py` | hardened `assert_ephemeral`; `readonly_target`; `TARGET_COMMANDS`; `--target` refused on write commands; docstring and help |
| `services/langgraph/tests/test_migration_authority.py` | new regression suite |
| `manifest.json` | regenerated pin for `scripts/db_migrations.py` only |
| `docs/migrations/production-migration-playbook.md` | Tooling row, §0a clean-target rule, §1 `ON_ERROR_STOP`/atomicity/runner/receipts |
| `docs/amcos-v14/rehearsal/production_readiness.md` | §A superseding pointer; §F connection roles and `ON_ERROR_STOP` |
| `docs/amcos-v14/rehearsal/production_initialization_manifest.md` | §4 runner invocation, atomicity, retry and receipts |
| `artifacts/amcos/hosted-init-remediation/20261212T061340Z-hirq/` | this deliverable set and sanitized evidence |

Not changed:

- any migration or rollback SQL;
- `sha256_manifest.json` and `REPORT.json` (historical);
- PR #369 and its threads.

## Residual risks

| Id | Risk | Severity | Confidence / mitigation |
| --- | --- | --- | --- |
| R1 | Rehearsal on PG 16.15; hosted Supabase runs PG 17.x | Medium | The historical PG 17.12 rehearsal matched the same metrics. Confidence ~85% that there is no version-specific drift |
| R2 | Target state unknown (clean vs populated) | High until B1 | Blocks Phase B; `detect` is read-only |
| R3 | No in-DB ledger, so production history stays UNKNOWN | Medium | Out-of-DB receipts plus `detect` |
| R4 | Data-effect detector regex fragility (F7) | Low | Today's set is proven behaviorally; future files need review |
| R5 | RLS DO block covers whatever `amc` tables exist (F8) | Low on a clean target | Verify with `detect` first |
| R6 | ~~Master `Backend on PostgreSQL` unverified at report time~~ | Closed | Baseline `4a27d8fc` and remediation `779a017b` both green, including Backend on PostgreSQL |
| R7 | PR #369 conflict and title/draft contradiction | Process | Owner/maintainer decision |
