# AMCOS Build Plan — #0 Live Deployment + #1 First Publishing Channel

**Status:** planning reference (not committed by default). Written 2026-12-10.
**Scope:** the two steps that turn the "brain with no hands" into a usable live product: deploy it, and give it one real publishing channel behind the existing approval gate.

---

## Platform decision (#1)

**First platform: Meta — Facebook Page first, Instagram Business second (one adapter, Graph API `graph.facebook.com`).**

Why Meta, and why in that order:
- **Biggest reach, one integration covers two surfaces** (FB Pages + IG Business) — matches "start with the big ones."
- **Facebook Page posting is the lowest-friction real external action**: a text/link post is a single Graph call and needs **no hosted media**, so it's the cleanest thing to prove the whole approval→dispatch→receipt→read-back loop end to end.
- **Instagram is deliberately second** because IG publishing is a **two-step** call (`POST /{ig-user-id}/media` to build a container, then `POST /{ig-user-id}/media_publish`) and **requires the image to already live at a public URL** — which means it depends on capability **#6 (external storage)**. Confirmed against Meta's current Content Publishing docs (Dec 2026).

**Assumptions / confidence:**
- Meta still supports Page + IG Business publishing via Graph API with app review per publishing permission, business verification, and a ~100-posts/24h IG limit. *(confidence: high — verified this week against developers.facebook.com.)*
- Exact permission strings and API version shift; the adapter pins an API version and the exact permissions are re-checked at build time. *(confidence: medium on the exact strings.)*

**Alternatives considered:** LinkedIn (best for B2B; API review is slow, Marketing Developer Platform gating) and X/Twitter (API now costly/restrictive). The adapter is provider-generic, so adding LinkedIn/X later is incremental, not a rewrite.

---

# PART A — #0 Live Deployment (prerequisite)

Nothing is "live" until the app is deployed, authenticated, and smoke-tested. Today the DB is prepared (`amc` schema migrated, `tenant_1`/`proj_1` seeded) but there is no verified Vercel deployment and no production auth user.

### A1. Engineering (me) — can do now, locally
1. Dry-run the production config path end-to-end against a **disposable local Postgres** (not the candidate Supabase project): `AMC_ENV=production`, `AMC_AUTH_MODE=supabase`, `AMC_DATABASE_BACKEND=postgres`, confirm startup **fails closed** on each missing/invalid value (auth mode, backend, CORS rules, publication/paid-media modes).
2. Verify `/health` (pure liveness, 200 always), `/ready` (200 only when config valid **and** `ping_database()` succeeds; 503 + secret-free errors otherwise), `/version` (null, not fabricated, when no deploy metadata).
3. Dry-run the **authenticated smoke suite** shape so it's ready to run the moment real auth exists.
4. Produce an exact, copy-pasteable env manifest for both Vercel projects (below).

### A2. Accounts / secrets (you)
**Superseded 2026-12-23:** the API is a container, not a Vercel project; see `docs/production-activation.md` §1.

Two Vercel projects bound to this repo + production branch:

| Project | Root dir | Key env (backend secrets are **not** committed) |
|---|---|---|
| `agent-mission-control-api` | `services/langgraph` | `AMC_ENV=production`, `AMC_AUTH_MODE=supabase`, `AMC_DATABASE_BACKEND=postgres`, `DATABASE_URL=<secret>`, `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `AMC_CORS_ALLOWED_ORIGINS=<exact web origin>`, `AMC_PUBLICATION_MODE=disabled`, `AMC_PAID_MEDIA_MODE=disabled`, `OPENAI_API_KEY=<optional>` |
| `agent-mission-control-web` | `apps/web` | `NEXT_PUBLIC_AUTH_MODE=supabase`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `NEXT_PUBLIC_API_BASE_URL=<exact backend origin>` |

Plus: create the **first Supabase Auth user** through the supported signup/admin flow (never insert into `auth.users` directly), then grant `amc.tenant_memberships` (`tenant_1` / `proj_1` / `owner`) for that verified UUID.

### A3. Deploy order (from `docs/production-activation.md`)
Verify Supabase healthy + `tenant_1`/`proj_1` → bind API project → inject backend secrets → deploy API → `/health` then `/ready` → bind web project → inject public config → deploy web → create first Auth user → grant membership → run authenticated smoke suite → mark ACTIVE only after all gates pass.

### A4. Test / smoke plan
- Unauthenticated: `/health` 200; `/ready` 200 with DB reachable, 503 (secret-free) when not.
- Authenticated: log in as the owner → create a project → start a run → reach the HITL gate → approve → confirm "delivery" (still no external effect).
- Negative: malformed CORS origin, wrong auth mode, missing DB config each **block startup**.

### A5. Exit criteria (#0 done)
Deployed revision reachable, owner can authenticate, authenticated smoke suite green, publication + paid-media still `disabled`. **Production = ACTIVE, zero external effects.**

**Effort:** M (my part ~days; the long pole is your Vercel/Supabase setup). **Risk:** medium (misconfig), mostly caught by the gate.

---

# PART B — #1 First Publishing Channel (Meta)

### B1. Adapter architecture

A provider-generic publishing adapter layer, plugged into the existing fail-closed seam (`integrations/publication.py`). The current `live` branch **raises**; we replace that with a registry lookup that *still fails closed* when no reviewed adapter is registered for the provider.

```
Approved artifact (Project OS / N4)        ← the approved content, hash-bound
        │
        ▼
Release handler (api/routes/agency.py)     ← only via /approvals/{id}/decide
        │   mode = AMC_PUBLICATION_MODE
        ▼
prepare_publication(provider, payload, idempotency_key)   (integrations/publication.py)
        │  disabled → blocked (unchanged)     dry_run → validated (unchanged)
        │  live → registry.get(provider) or FAIL CLOSED (no raise-all)
        ▼
PublicationAdapter (Protocol)
   ├─ validate(payload) -> ValidationResult        # schema, caption/link limits
   ├─ publish(payload, idempotency_key) -> Receipt  # the real Graph call(s)
   └─ verify(receipt) -> VerificationResult         # read the post back
        │
        ▼
Outbox write-ahead intent (agency/reliability/outbox.py) keyed by idempotency_key
        │   → exactly-once; replay can't double-post
        ▼
publication_jobs row (persistence/operations.py)   # status + remote id/permalink receipt
        │   delivered | failed | blocked ; UNKNOWN → reconcile via outbox
        ▼
Verified delivery (read-back confirms the live post exists)
```

**Adapter interface (new, provider-generic):**
```python
class PublicationReceipt(TypedDict):
    provider: str
    remote_id: str          # e.g. Facebook post id / IG media id
    permalink: str | None
    raw: dict               # provider response, redacted of tokens

class PublicationAdapter(Protocol):
    provider: str
    def validate(self, payload: dict) -> ValidationResult: ...
    def publish(self, payload: dict, idempotency_key: str) -> PublicationReceipt: ...
    def verify(self, receipt: PublicationReceipt) -> VerificationResult: ...
```
A module-level `REGISTRY: dict[str, PublicationAdapter]`. `publication.py` `live` branch: `adapter = REGISTRY.get(provider)`; if `None`, persist a blocked job with reason `publication_adapter_absent` (keeps the literal `publication_disabled` contract elsewhere so `verify_production_readiness.py` still passes).

### B2. Exact code touch-points
- `services/langgraph/integrations/publication.py` — replace blanket `raise` on `live` with registry lookup; keep `disabled`/`dry_run` byte-identical.
- `services/langgraph/integrations/publishers/meta.py` *(new)* — the Meta adapter (FB Page + IG).
- `services/langgraph/integrations/publishers/__init__.py` *(new)* — registry + registration.
- `app/config.py` — extend `PublicationConfig` with per-provider enablement + the Meta token **presence boolean** (never the token itself).
- `persistence/operations.py` — ensure `publication_jobs` stores `remote_id`/`permalink` receipt fields (migration if absent — through the one artifact/ops store, no parallel table).
- `scripts/verify_production_readiness.py` — add: `live` + registered reviewed adapter = allowed; `live` + no adapter = still fails. Keep the existing negative test.
- Tests under `services/langgraph/tests/` + a Zod twin / fixture if any API-visible model is added.
- Network allowlist: backend egress must allow **`graph.facebook.com`** (environment network policy).

### B3. Meta payload mapping
- **Facebook Page (canary target):** `POST https://graph.facebook.com/<ver>/{page-id}/feed` with `message` (+ optional `link`); image post → `/{page-id}/photos`. Auth = **Page access token** derived from a **System User** long-lived token (robust server-to-server), not a user token.
- **Instagram Business (second):** `POST /{ig-user-id}/media` (`image_url` must be a public URL + `caption`) → poll container status → `POST /{ig-user-id}/media_publish?creation_id=...`. Depends on **#6 storage** to host the image. Limit ~100 API posts / 24h.
- Token stored as a **network/env secret** (presence-boolean in config only); never in `NEXT_PUBLIC_*`, never printed.

### B4. Accounts / creds + permissions (you)
1. **Meta Developer account** + a **Business-type App**.
2. **Meta Business verification** (can take days–weeks; can be rejected — plan for it).
3. A **Facebook Page** you own for the canary; for IG: an **Instagram Professional account linked to that Page**.
4. **App Review + Advanced Access** for publishing permissions (separate submission per permission): Page posting (`pages_manage_posts`, `pages_read_engagement`, `pages_show_list`) and, for IG, `instagram_basic` + `instagram_content_publish` (names re-verified at build).
5. A **System User** in Business Manager with a long-lived token, assigned to the Page/IG asset.
6. You accept Meta's platform terms + content policy.

### B5. Test plan
- **Unit:** `validate()` (caption/link limits, required fields); artifact→Meta payload mapping; error-code mapping (Meta error → `failed`/`blocked`/`UNKNOWN`); token-redaction in `raw`.
- **Idempotency (critical):** same `idempotency_key` replayed → **one** post, not two (outbox write-ahead). This is the classic double-publish bug; it gets a dedicated test.
- **Integration (staging):** against a **throwaway Facebook Page** + the app in development mode / test token — real Graph calls, not mocks, but to a Page nobody sees.
- **Gate:** `verify_production_readiness.py` — `live`+adapter allowed; `live`+absent still fails; negative test preserved.
- **Read-back:** `verify()` fetches the created post by `remote_id` and confirms it exists and matches.
- **E2E:** existing agency smoke still green; new publish-path e2e runs in `dry_run`.

### B6. Canary plan (staged, with kill switch)
- **Phase A — dry-run in production:** `AMC_PUBLICATION_MODE=dry_run`. Approved content validates against live config; **nothing posts**. Confirms wiring + payloads.
- **Phase B — live to a private test Page:** `live`, Meta provider enabled, target = your **unlisted/test Page**. One approved post → `verify()` read-back → replay the idempotency key to prove no double-post → delete via API.
- **Phase C — live canary to the real Page:** one low-stakes, human-approved post, monitored. Rollback = delete the post via Graph API. Then widen cadence/content.
- **Kill switch:** set `AMC_PUBLICATION_MODE=disabled` → instant stop (code already fails closed). Per-provider enable flag + freeze give finer control.

### B7. Exit criteria (#1 done)
A human-approved piece of content posts to a real Facebook Page via the adapter, the post is **read back and verified**, replay does **not** double-post, the kill switch works, and all seven CI gates stay green. IG follows once #6 (storage) lands.

**Effort:** M for FB Page (my code ~1–2 focused sessions once egress + a test token exist; the long pole is **your** Meta business verification + app review, which can be weeks). IG adds S–M on top of #6. **Risk:** medium — a real post is public; Phases A/B contain it before any real audience.

---

## Dependencies & sequence
1. **#0 deploy** (blocks everything).
2. **#1 FB Page** canary (Phases A→B→C).
3. **#6 storage** → **#1 Instagram**.
4. Then #7 analytics read-back for the live channel, and onward per the capability map.

Hard dependency to flag early: **Instagram needs public image hosting (#6)**; don't promise IG before storage is live. Facebook Page text/link posting has no such dependency — that's why it's first.

## Risks & mitigations
| Risk | Mitigation |
|---|---|
| Meta business verification / app review delay or rejection | Start it **now**, in parallel with #0; FB Page first needs fewer permissions than IG |
| Double-publish on retry | Outbox write-ahead keyed by idempotency key + dedicated replay test |
| Public mis-post | Phase A dry-run + Phase B private test Page before any real audience; API delete rollback |
| Token leakage | Secret-only storage, presence-boolean in config, redaction in stored `raw`, never in `NEXT_PUBLIC_*` |
| Egress blocked | Add `graph.facebook.com` to the environment network policy before Phase B |
| API version drift | Pin API version in the adapter; re-verify permissions at build |

## What I can start now vs. blocked on you
- **Now (local, no approval, no external effect):** A1 config dry-run + `/ready` verification on a disposable local Postgres; author the adapter interface + registry + Meta adapter skeleton + unit/idempotency tests, all exercised in `dry_run`/mock; wire the readiness-gate change. All of this is reviewable and touches nothing external.
- **Blocked on you:** the two Vercel projects + secrets + first auth user (#0 go-live); the Meta app, business verification, app review, test Page + token (#1 Phases B/C); authorizing the network egress and the actual live flip.

> Reminder: building and even deploying is still fail-closed — `AMC_PUBLICATION_MODE` stays `disabled` until you explicitly authorize Phase B, and the live flip is a separate approval each time.
