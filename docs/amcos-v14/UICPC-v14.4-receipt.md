# AMCOS Ω — UICPC v14.4 receipt: F-001 activation, superseded-code removal

- schema_version: `amcos-uicpc-receipt/14.4`
- repository: `eyeszik/agent-mission-control-os`
- base_sha: `68197aac` (the merged #316 squash on `master`)
- branch: `claude/upbeat-ramanujan-bkqmzx`, restarted from master after #316 merged
- lineage: v14.3 receipt (`UICPC-v14.3-receipt.md`); this turn closes two of that receipt's open items and reaches the hard limit on the other two
- unauthorized effects: **0** — no production access, migration, backup, deploy; publish/spend/send stay fail-closed; `AMC_DB_RLS_MODE` stays off

## 1. What this turn resolved

| v14.3 open item | Outcome |
|---|---|
| **F-001** shared halt + JTI wiring | **DONE** (`72fa2441` + `5acc61a7`) |
| **Deletions** (`reliability/api.py`, `graph/build.py`) | **DONE** (`8d45a152`) |
| `adaptive_reschedule` wiring | **BLOCKED on one owner decision** — see §4; the "obvious" auto-wiring is unsafe |
| production identity | **BLOCKED on owner facts** — unchanged from v14.3 §8 |
| genuine SOP adoption | **BLOCKED on two real humans** — I will not impersonate either |

Also: **Claude-BugHunter** validated as a separate operator-level plugin (§5) — nothing vendored into this repo.

## 2. F-001 — shared halt + capability-JTI, now enforced by the gateway

**Before:** `security/distributed.py` (DB-backed ASI10 halt + ASI03 JTI replay) had no non-test caller; its tables were created by runtime DDL that swallowed errors; `capability_jtis` carried `tenant_id` with no `amc_tenant_isolation` policy, which would have failed `test_tenant_rls` once wired. That was v14.3 blocker **B-1**.

**Now:**
- **Real migration owns the tables.** SQLite v24 and Postgres `20261130_amc_distributed_security_v1`. Both are **global** security infrastructure (no `tenant_id`), **RLS enabled, no policy, REVOKE from anon/authenticated** — exactly the `amc.hmac_replay_nonces` precedent. A tenant-isolation policy would be *wrong*: a JTI must be unique system-wide, and a global/tenant halt must be visible regardless of the transaction's tenant context. The lazy `_ensure_*` DDL is gone; the JTI insert no longer writes `tenant_id`.
- **Generated companions:** `supabase/rollback/20261130_….down.sql` (catalog-diff rollback) and `acceptance/migration_mapping.json` + the mapping doc, from `db_migrations.py rollback` / `mapping`. The two tables map by name; `tables_without_disposition` stays `[]`, `NOT_IN_POSTGRES` stays 0.
- **Gateway wiring** (`agency/council/gateway.py`, the single tool path for local and MCP): checks the shared halt before `admit`, and records the capability JTI after the process-local `verify`, composed with the in-process registry. **Fail-closed:** unreadable halt store → deny 423; cross-worker replay → deny 403; saturated/unusable JTI store → deny 503.
- **Manifest:** the migration and `distributed.py` joined the tracked set (**391 files**); `gateway.py`/`sqlite_db.py` hashes regenerated. CLAUDE.md count updated.

**Tests** (`test_gateway_distributed_security.py`, driving the real `gateway.invoke`; a canary confirms all five fail without the wiring):
- a global and a tenant halt set "by another worker" stop this gateway (423) and recover on clear;
- a capability JTI already recorded elsewhere is refused (403);
- an unreadable halt store and an unusable JTI store each fail closed.

**Verification:** 140/140 of the security + migration + council + approval + trust PG subset on **PostgreSQL 16 and 17**; `test_tenant_rls` holds (every amc table has RLS; the two new tables have no `tenant_id` and no policy, no FORCE); `test_migration_roundtrip` 14/14 on both majors; the migration detector now reads **22** migrations. Full SQLite backend suite: running locally and delegated to hosted CI (the authority for the whole-suite run on the exact revision); the v14.3 baseline on this container had 8 environment-only failures (7 WebGL in the stand-in Chromium, 1 pydantic-version docs URL) that are not code defects.

## 3. Deletions (`8d45a152`)

Both approved, both zero-importer:
- `agency/reliability/api.py` (`create_reliability_router`) — never mounted; its reads are served natively by `/runtime/projects/{id}/trust*` and the native `/trust/audit` added in v14.3.
- `graph/build.py` (`build_workflow`) — the old generic LangGraph scaffold, superseded by `graph/agency/build.py`.

**Chain analysis:** everything `build.py` imported is shared and stays (`GraphState` is used by the live `graph/agency` pipeline; checkpoints are used widely). The `graph/nodes/*` it wired keep their own test consumers but now have no production wirer — a **test-only subsystem**, left in place (chain-deletion is not done; it would need its own decision). App still imports (31 routes); trust/node/checkpoint tests pass.

## 4. `adaptive_reschedule` — one decision needed (not fabricated)

The helper is pure and has a TS parity fixture. Wiring it into the live scheduler is **unsafe as the obvious design**: because publication is permanently fail-closed, `_run_delivery` marks essentially every delivery job `BLOCKED` (`PUBLICATION_UNAVAILABLE`). Auto-rescheduling on `BLOCKED` would slide every job through the whole calendar, every tick. So "blocked slot" cannot mean "status == BLOCKED".

This is a genuine product decision (v14.3 blocker **B-3**), so I did not invent it. Recommended resolution: an **operator-triggered** reschedule of one specific job to the next open slot (human-in-the-loop, can't churn, matches AMCOS governance), vs. leaving it a documented helper. One question is posed to the owner; on an answer I wire it immediately. The content-calendar doc already states it is not auto-wired.

## 5. Claude-BugHunter — validated, separate operator-level plugin

Upstream `elementalsouls/Claude-BugHunter` @ `a3c39aa`, MIT + CC BY 4.0. It is a **Claude Code plugin**, not AMCOS code; the chosen integration installs it at the operator level and **nothing is vendored into this repo**.

Validated in-container as data (no run against any target, no scanning):
- `plugin.json` / `marketplace.json` valid; **85 skills, 16 commands**.
- Its own offline test suite: **344 tests + 58 subtests pass**; the HackerOne MCP test mocks the network.
- `cbh` CLI imports and runs a real offline operation (`classify` matched a URL to the correct hunt skills, no network).

Install (operator runs these in their own Claude Code; not runnable from this cloud session, no attached machine):
```
/plugin marketplace add elementalsouls/Claude-BugHunter
/plugin install claude-bughunter@elementalsouls
```
HackerOne API username/token are optional and go through the plugin's secure config, never chat. The recon/MCP paths reach external hosts by design, so keep it out of any production AMCOS environment and run it only against targets you are authorized to test.

## 6. Still blocked on you (unchanged)

- **adaptive_reschedule:** operator-triggered reschedule endpoint (recommended) or leave as helper? (§4)
- **Production identity:** is anything deployed, and is Supabase project A the production DB? (v14.3 §8)
- **SOP adoption:** needs a real requester and a different real approver, each in their own session; I never act as either.

## 7. Commits this turn (branch `claude/upbeat-ramanujan-bkqmzx`, on `68197aac`)

| SHA | Change |
|---|---|
| `72fa2441` | F-001 shared halt + JTI wiring (migration, gateway, tests, manifest) |
| `8d45a152` | delete superseded `reliability/api.py` and `graph/build.py` |
| `5acc61a7` | F-001 migration rollback + SQLite→Postgres mapping |

Local verification only; hosted CI runs when the branch is pushed and a PR opened.
