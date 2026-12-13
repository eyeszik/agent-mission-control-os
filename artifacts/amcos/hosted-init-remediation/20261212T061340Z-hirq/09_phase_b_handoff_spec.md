# Phase B — execution handoff (SPECIFICATION ONLY; NOT EXECUTED)

Phase B may run only after G8, G9 and G10 are closed by the owner, by the owner's designated runner, from an approved commit that contains this remediation.

1. **Freeze.** Use the approved commit. Run `verify_manifest.py` and confirm `sha256_manifest` is unchanged for all 22 files.
2. **Identity.** Satisfy §0a (clean-target rule). Run read-only `detect --target` and `manifest --target`, and record the digest in the approval.
3. **Exclusivity.** Use one runner. Before the first file, take `select pg_try_advisory_lock(<owner-chosen key>)` on a separate session held for the whole run, and abort if it returns false. This needs no schema change.
4. **Apply.** For each file in order 01→22: `psql -X -v ON_ERROR_STOP=1 "$PROD_DSN" -f wrapper(<file>)`, using the §1 template (5s lock / 120s statement timeouts).
   - On a non-zero exit, STOP. Do not continue, and do not raise the timeouts.
5. **Receipt per file** (outside the DB, append-only): filename, sha256, start/end UTC, exit code, runner id. There is no in-database ledger, per the mission constraint.
6. **After a failure at file k.** Files 1…k−1 are committed. Re-run `detect`, build a fresh manifest and get a fresh approval before any retry. Use the k-th rollback only on the owner's decision.
7. **Post-apply (§6).**
   - `/ready` returns 200.
   - `detect` reports all files APPLIED.
   - The catalog matches the rehearsal: 92 tables, 92 RLS, 0 FORCE, 84 policies, 0 anon/authenticated grants.
   - `AMC_DB_RLS_MODE=off` is unchanged.
8. **Forbidden throughout:**
   - the Supabase CLI ledger and renumbering;
   - FORCE RLS and scoped RLS activation;
   - publication, paid media and send;
   - any use of `scripts/db_migrations.py` to write the target (it refuses).
