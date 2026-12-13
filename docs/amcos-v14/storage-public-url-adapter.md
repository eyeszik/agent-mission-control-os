# Capability #6 — Public-URL object storage adapter

Status: **built, inert, fail-closed.** Enables nothing in production yet.

## Why this exists

Instagram content publishing is a two-step Graph API flow:

1. `POST /{ig-user-id}/media` with a **publicly reachable `image_url`** → returns a creation id
2. `POST /{ig-user-id}/media_publish?creation_id=…`

Meta's servers fetch `image_url` themselves, so the bytes must be served from a
URL reachable on the public internet. The agency already stores rendered media
bytes in the canonical content-addressed artifact store
(`persistence/artifacts.py` → `artifact_objects` / `amc_artifact_versions`),
but that store only exposes `put/get/delete/exists` — there was no way to hand
an existing object a public URL. Capability #6 fills exactly that gap, and
nothing more.

## What it is

`services/langgraph/integrations/storage/` — a **resolver layered on the
existing store**, not a second store (no new table, no new migration):

| file | role |
|------|------|
| `base.py` | `PublicUrlRequest`/`PublicUrlGrant`, the `PublicUrlResolver` protocol, `resolve_public_url()` orchestration (`availability → object_exists → build_url`), `get_public_url_resolver()` factory |
| `local.py` | `LocalFilesystemResolver` — reports itself **unavailable** (a filesystem path is not reachable by Meta), so resolution refuses |
| `r2.py` | `R2PublicUrlResolver` — public-base or presigned-GET URL; existence backend and presigner injected; `build_default_r2_resolver()` wires the real deps from env, reusing the canonical artifact backend |
| `mock.py` | `MockPublicUrlResolver` — in-memory, for tests |

All types are internal dataclasses/Protocols (no API-visible Pydantic), so no
Zod twin / ontology-parity obligation. All files are new and untracked, so the
integrity manifest does not drift.

## Fail-closed posture (unchanged gates)

* Default backend is `local` → resolver is unavailable → `resolve_public_url`
  raises `StorageNotConfigured`. Instagram publish therefore stays blocked.
* A public URL requires `AMC_OBJECT_STORAGE_BACKEND=r2` **and** real R2
  credentials **and** either `R2_PUBLIC_BASE_URL` or a boto3 presigner.
* `AMC_OBJECT_STORAGE_BACKEND=r2` **still fails `verify_production_readiness`**
  today — the gate in `app/config.py` is deliberately left untouched. Turning
  this on in production is a separate, explicit operator decision (credentials
  + a public bucket/domain + the entitlement/terms recheck), not a side effect
  of this adapter existing. `test_storage_adapter.py` pins that fact.
* A URL is only ever issued for an object that already exists in the store, so
  it can never point at bytes the store never accepted.

## Remaining to actually serve Instagram media (not done here)

1. Operator provisions an R2 bucket with a public base domain (or confirms
   presigned-GET is acceptable to Meta's fetcher) and supplies `R2_*` env.
2. Relax the `AMC_OBJECT_STORAGE_BACKEND` production gate to accept `r2` once
   the above is reviewed.
3. Wire `resolve_public_url` into the Instagram container step in
   `integrations/publishers/meta.py` (its IG `publish` path currently raises
   not-enabled) and extend the adapter tests to the two-step flow.
4. Meta business verification + app review for `instagram_content_publish`
   (tracked in `meta-app-review-submission-guide.md`).
