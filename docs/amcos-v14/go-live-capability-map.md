# AMCOS — Go-Live Capability Map

**Status:** planning reference (not committed by default). Written 2026-12-08.
**Purpose:** for each real-world capability, what exists now, what code I build, what you must provide, difficulty, risk, and the order to do it in.

> Framing: the system is "fail-closed" — the default is OFF until a real adapter is built and deliberately enabled. Going live does NOT mean disabling safety; it means building the engine *behind* each approval gate and turning it on channel-by-channel. Several capabilities are hard-stopped in code (e.g. `publication.py` raises on `live`; `paid_media.spend_execution_available()` returns `... and False`), and `scripts/verify_production_readiness.py` *requires* that a `live` mode fails until an adapter exists. So each go-live is: build adapter → remove that capability's hard stop deliberately → add tests → pass the gate.

Effort sizes (rough, confidence medium unless noted):
- **S** = days · **M** = ~1–3 weeks · **L** = ~1–2 months · **XL** = multi-month + ongoing ops
- "Me" = engineering I can do in-session. "You" = accounts/credentials/legal/money I cannot do for you.

---

## 0. FOUNDATION — Live deployment (nothing is "live" without this)

**Superseded 2026-12-23:** the API is a container, not a Vercel project; see `docs/production-activation.md` §1.

Everything below assumes a real, reachable, authenticated deployment. Today the DB is *prepared* (Supabase project, `amc` schema migrated, `tenant_1`/`proj_1` seeded) but there is **no verified Vercel deployment, no production auth user, and no authenticated smoke test has ever run.**

| | Detail |
|---|---|
| **Now** | DB prepared; code supports `AMC_ENV=production`, Supabase auth, Postgres. Not deployed. |
| **Me (code)** | Verify prod config path end-to-end; wire `/health` + `/ready`; fix anything the authenticated smoke suite surfaces. |
| **You** | Create/bind 2 Vercel projects (`web` → `apps/web`, `api` → `services/langgraph`); inject secrets (`DATABASE_URL`, `SUPABASE_URL`, publishable key, CORS origin); create the first Supabase Auth user; grant that user `amc.tenant_memberships` (owner). |
| **Gate** | Follow `docs/production-activation.md` steps 1–13 exactly; mark ACTIVE only after the authenticated smoke suite passes on the deployed revision. |
| **Effort / Risk** | **M**. Risk: medium — misconfig (CORS, DB URL, auth mode) is the usual failure; the gate catches most. This is the prerequisite for #1–#8. |

---

## 1. Content publishing (social / blog / CMS)  ← recommended first live channel

| | Detail |
|---|---|
| **Now** | `integrations/publication.py` — `disabled` (logs a blocked job) or `dry_run` (validates, never sends). `live` raises. |
| **Me (code)** | Build a real provider adapter behind the mode switch for ONE platform (e.g. a CMS, or one social API); map approved artifact → platform payload; idempotent dispatch keyed on the existing idempotency key; store the real post id/URL as the publication receipt; read-back verify; remove the `live` hard stop for that provider only. |
| **You** | A platform account + app/API credentials (and for most social APIs: app review/business verification, which can take days–weeks and can be rejected); agree to that platform's terms + content policy. |
| **Gate** | `verify_production_readiness.py` must still pass with the adapter present; new adapter needs its own tests (sandbox/staging post, failure/retry paths); approval → dispatch wired through the existing `/approvals/{id}/decide` path only. |
| **Effort / Risk** | **M** (one platform). Risk: medium — a bad publish is public and not always reversible; mitigate with a staging account first. Each additional platform ≈ another **S–M**. |

---

## 2. Paid media / ad spend (Meta, Google, TikTok…)

| | Detail |
|---|---|
| **Now** | `integrations/paid_media.py` — authorization ledger only; `spend_execution_available()` hard-coded off. ACE v12 has spend *reservation* against ceilings but every provider is a sandbox fake. |
| **Me (code)** | Real ad-platform adapter (campaign/adset/creative create, budget set, pause); wire approved spend-authorization → real reservation → dispatch; enforce per-action/project/client/day/month ceilings against the live account; reconciliation (`UNKNOWN → RECONCILING`) against the platform's reported spend; remove the hard-off. |
| **You** | Ad account(s) with **business verification** (Meta/Google — often the long pole, days–weeks); API access/developer app; a **funded payment method**; explicit owner/admin approval policy for money; legal sign-off to spend. |
| **Gate** | Readiness gate + step-up approval for money (owner/admin, separate from content approval); budget-ceiling tests; dry-run against platform sandbox before real spend; a small real-money canary. |
| **Effort / Risk** | **L**. Risk: **high** — bugs burn real budget fast; platform policy violations can suspend accounts. Do after #1 is proven. |

---

## 3. Email / SMS sending + CRM journeys

| | Detail |
|---|---|
| **Now** | Project OS CRM journeys never send; no email/SMS executor. |
| **Me (code)** | Adapter for an ESP/SMS provider (send, templated content from approved artifacts, suppression/unsubscribe handling, bounce/complaint webhooks); wire journey steps → real send behind approval; delivery receipts + read-back. |
| **You** | ESP/SMS account + API key; **verified sending domain** (SPF/DKIM/DMARC) or phone number/short code; compliance decisions (CAN-SPAM/GDPR/TCPA, consent lists). |
| **Gate** | Readiness gate; suppression-list + consent tests; staging send to seed addresses; rate limits. |
| **Effort / Risk** | **M–L**. Risk: medium-high — deliverability damage and compliance exposure if consent/unsubscribe is wrong. |

---

## 4. Hosted AI image / video generation

| | Detail |
|---|---|
| **Now** | Local only (Blender stills, FFmpeg video, SVG). Hosted image/video providers declared but **DISABLED**; reported as "provider gaps," never faked. |
| **Me (code)** | Adapter to a hosted generation provider through the existing provider-neutral media fabric; capability entitlement/pricing/terms recheck; results stored as Project OS `media_asset` + verified + approval-gated (same as local renders). |
| **You** | Provider account + API key; budget (these cost per generation); terms/licensing acceptance for commercial output. |
| **Gate** | Media-fabric provider enablement checks; cost accounting; same approval/verify path as existing visual engine. |
| **Effort / Risk** | **M**. Risk: medium — cost control + output-rights/licensing are the main concerns. Lower stakes than #2/#3 because output still stops at approval. |

---

## 5. Live database writes / production initialization (the "R3" item)

| | Detail |
|---|---|
| **Now** | DB prepared; the `owner_approval.md` R3 record is a *draft* with PENDING fields. Hosted initialization is BLOCKED; several fields can only be verified at execution and weren't verifiable from here. |
| **Me (code/process)** | Finish the migration/initialization runbook; expand→backfill→contract migrations; verify against a **disposable local Postgres** only (never the candidate project); independent read-back. |
| **You** | Complete the R3 approval: confirm DB identity (§0a 2-of-3 + owner confirmation), restore-point, maintenance window; provide secret references (not values in chat); authorize execution against the real project. |
| **Gate** | R3 record fully signed; §0a/§0b corroboration; no schema-only rollback that would strand data migrations 06/21; owner approval. |
| **Effort / Risk** | **M**. Risk: **high** — wrong target or bad migration can lose/corrupt real data. Strictly gated; do deliberately, with a restore point. |

---

## 6. External object storage (R2) / DAM assets leaving the box

| | Detail |
|---|---|
| **Now** | R2 binding is unverified and fails closed; DAM is local. |
| **Me (code)** | Verify + wire the R2 (S3-compatible) adapter; signed URLs; lifecycle; read-back integrity. |
| **You** | R2/S3 account + bucket + credentials; retention/access policy. |
| **Gate** | Readiness; integrity read-back tests. |
| **Effort / Risk** | **S–M**. Risk: low-medium (mostly access-control correctness). Often a dependency of #1/#4 if assets must be publicly hosted. |

---

## 7. Real analytics read-back (actual performance metrics)

| | Detail |
|---|---|
| **Now** | First-party lifecycle analytics only; campaign performance metrics are **deferred** / `NOT_MEASURED` by design (never fabricated). |
| **Me (code)** | Adapters to pull real metrics from the publish/ad/email providers; map to the analytics store; keep `NOT_MEASURED` wherever a source is absent. |
| **You** | Read API access on the same accounts from #1–#3. |
| **Gate** | No fabricated metrics; provenance preserved. |
| **Effort / Risk** | **M**. Risk: low. Naturally follows #1–#3 (needs those accounts live first). |

---

## 8. Always-on automation (scheduler / durable worker)

| | Detail |
|---|---|
| **Now** | No deployed worker; scheduler + durable runtime tick only via explicit `POST …/scheduler/tick`. So nothing runs "by itself" yet. |
| **Me (code)** | Deploy a worker/cron to drive ticks on a schedule; leases/fencing already exist; health + alerting. |
| **You** | A place to run it (Vercel cron / a worker host); decision on cadence. |
| **Gate** | Idempotency/lease tests under concurrency; monitoring. |
| **Effort / Risk** | **M**. Risk: medium — "always on" means failures happen unattended; needs monitoring before trusting it. Do last, once live actions are proven. |

---

## Recommended sequence

1. **#0 Live deployment** (nothing is live without it).
2. **#1 Publishing — one platform** (lowest-stakes real external action; proves the approval→dispatch→receipt→read-back pattern).
3. **#4 Hosted generation** and/or **#6 storage** (still approval-gated; unlocks richer output).
4. **#7 Analytics** for the live channel.
5. **#3 Email/SMS** (compliance-heavy).
6. **#2 Paid media** (highest money risk — only after the pattern is battle-tested).
7. **#8 Always-on worker** (automate once each action is trusted).
8. **#5** happens whenever the live DB cutover is actually authorized (gates #0 and is its own approval).

## What stays true throughout

- Keep every approval gate. "Live" means the engine exists behind the gate — not that the gate is removed.
- No capability is faked: `NOT_RUN` / `BLOCKED` / `PROVIDER_GAP` are never passes.
- I can't create your accounts, pass platform verification, accept terms, or spend money — those are yours.
- Each channel is built, tested in staging, canaried small, then widened.
