# B1 target identity and B2 backup qualification

## B1 — `wttopdrzbsevxggfoejm`: **BLOCKED**

| Read-only check (2026-12-12) | Result |
| --- | --- |
| Supabase MCP `get_project(wttopdrzbsevxggfoejm)` | refused: "You do not have permission to perform this action" |
| Supabase MCP `list_projects` | 2 projects in the connected org, both ACTIVE_HEALTHY (they were inactive earlier); neither is the target |
| SQL against the target | not attempted (no authorization, no credential, no mutation) |

Two-of-three corroboration is not achievable from this session. For a **clean** target the playbook §0a now requires **both** of the following, plus written owner confirmation:

- the deployment `DATABASE_URL` host;
- `/ready` returning 200 together with `/version` showing the commit.

**Minimal owner input:** read those two values from the dashboards and confirm in writing. Never share the password.

## B2 — backup: **BLOCKED**

There is no read access to the target project's backups. The owner must record one of:

- a restore-point or backup id plus its timestamp (UTC), taken before apply;
- or an explicit written statement that the target is clean and empty, with acceptance that recovery means drop and rebuild.

This session did not purchase or enable PITR, did not change backup settings and did not restore anything. Migrations 06 and 21 change rows that a rollback cannot restore (see `05`). That matters only if the target already has `amc.approvals` rows; on a clean target they are no-ops.
