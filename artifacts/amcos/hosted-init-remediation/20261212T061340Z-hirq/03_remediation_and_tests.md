# Remediation and test results

## Code — `scripts/db_migrations.py`

`assert_ephemeral` is strengthened, not weakened.

- **Parsing.**
  - It parses the DSN with `psycopg.conninfo.conninfo_to_dict`, which applies the same precedence libpq uses, so it sees the effective host.
  - It requires the `postgresql://` scheme.
  - It refuses the DSN if any host is not `127.0.0.1`/`localhost`/`::1` or any `hostaddr` is not loopback.
- **Overrides.** It also refuses:
  - any `service=` entry;
  - any of `PGHOSTADDR`, `PGSERVICE` or `PGSERVICEFILE` being set.
- **Error message.** It names the offending host or parameter and never echoes the password.

`--target` can now only be read:

- `readonly_target()` sets `conn.read_only` and `set transaction read only`.
- It requires the server to report `transaction_read_only = on`.
- It always rolls back and closes the connection, including after an exception.
- `readonly_snapshot` and `target_identity` both use it.

`main()` refuses `--target` for `apply`, `rollback`, `mapping` and `backfill`. `TARGET_COMMANDS` is exactly `detect`, `manifest` and `verify-manifest`.

`manifest.json` was regenerated with the CLAUDE.md recipe. Only the `scripts/db_migrations.py` pin changed.

## Docs

- `production_readiness.md`: §A nit points to the superseding record; §F has the two connection roles and the `ON_ERROR_STOP` requirement plus per-file atomicity.
- `production_initialization_manifest.md` §4: `psql -X -v ON_ERROR_STOP=1`, single runner, per-file receipts, and retry only after a fresh `detect`.
- `production-migration-playbook.md`:
  - Tooling row: corrected the localhost claim;
  - §0a: rule for a clean target;
  - §1: `ON_ERROR_STOP` is mandatory, atomicity is per file not per set, one runner at a time, receipts.

## Tests (executed)

Disposable PostgreSQL 16.15 at `127.0.0.1:55440`, trust auth, scratch only.

| Suite | Result |
| --- | --- |
| `test_migration_authority.py` (new) plus decision/detect/manifest/roundtrip | **93 passed** in 26.2s (68 before the change) |
| 7 `verify_*` gates | all rc=0, before and after the doc edits |
| `compileall`, `ruff --select E4,E7,E9,F` | pass |

What the new tests cover:

| Required case | Test |
| --- | --- |
| valid scratch DSN | loopback forms accepted, including `?hostaddr=127.0.0.1` |
| non-ephemeral DSN rejected | hosted host, `?host=`, `?hostaddr=`, `service=`, multi-host, keyword form, unix socket, each env var |
| target routing | `TARGET_COMMANDS` pinned; `apply`/`rollback`/`mapping`/`backfill` with `--target` refused |
| read-only transaction | `create table` on the target raises `ReadOnlySqlTransaction`; nothing persists |
| rejected target mutation | `detect` leaves the target catalog digest unchanged |
| failed target connection | port 1 raises `OperationalError` |
| target refused by the server | nonexistent database raises `OperationalError`. Password-auth failure was NOT_RUN: the cluster uses trust auth, so this case is a stand-in |
| cleanup after an exception | connection closed after an exception inside `readonly_target` |
| scratch/target confusion | hosted `--dsn` with `detect` is refused |
| redaction | every refusal message is checked for absence of the password |

NOT_RUN: the full backend suite and the `test_tenant_rls*` suite. Only the migration-harness surface changed.
