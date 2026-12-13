# B3 — Owner approval package (fields intentionally PENDING; non-delegable)

Claude does not fill these on the owner's behalf. No CI run, rehearsal, hash or this document is approval.

| Field | Value |
| --- | --- |
| OWNER_NAME | `<PENDING — owner>` |
| DATABASE_IDENTITY (ref + host observed in deployment + /version commit) | `<PENDING — owner>` |
| TARGET_STATE (clean / populated) + `detect` output digest | `<PENDING — owner runner, read-only>` |
| RESTORE_POINT / backup id + UTC | `<PENDING — owner>` |
| MAINTENANCE_WINDOW (UTC) | `<PENDING — owner>` |
| DESIGNATED_RUNNER (person/system; single) | `<PENDING — owner>` |
| APPROVED_COMMIT (must include this remediation) | `<PENDING — owner>` |
| APPROVED_FILE_SET (manifest digest from `manifest --target`) | `<PENDING — owner>` |
| ROLLBACK_AUTHORITY + stop criteria | `<PENDING — owner>` |
| SIGNATURE + UTC | `<PENDING — owner>` |

Pre-conditions the owner attests to:

- `AMC_DB_RLS_MODE` stays `off`;
- no FORCE RLS;
- publication and paid-media stay disabled;
- no Supabase CLI ledger writes;
- no renumbering.

The PR #369 `owner_approval.md` delta (`2256389b`) is the prior draft of this record. Reconcile it on master in a new draft PR, if that is authorized.
