# Publishing providers and the paid-media boundary

## Provider contract

```python
class PublicationProvider(Protocol):
    name: str
    mode: ProviderMode            # DISABLED | DRY_RUN | LIVE
    def prepare(request) -> dict
    def validate(prepared) -> list[str]
    def preview(prepared) -> dict
    def publish(prepared, *, idempotency_key) -> ProviderResult   # may raise ProviderUncertain
    def verify(*, idempotency_key) -> ProviderResult | None       # read-back
    def update(external_ref, prepared) -> ProviderResult
    def remove(external_ref) -> bool
```

Attempt states:

```
SPEC → VALIDATED → AUTHORIZED → APPROVED → EXECUTING → READBACK → RECONCILED → VERIFIED
                                                     ↘ UNCERTAIN ↗      ↘ FAILED / BLOCKED
```

Every attempt persists three receipts, built from the existing execution-proof models:

- a **DispatchPermit**: work order, snapshot hash, dependency version refs, approval refs and tool contract;
- an **ExecutionReceipt**: args hash, idempotency key, attempt number and returned state;
- an **ObservationReceipt**: expected versus observed postcondition, and whether they match.

**Uncertain outcomes** (a timeout or a dropped connection) are resolved by `verify(idempotency_key)`, never by publishing again:

- **Found:** the attempt is RECONCILED, then VERIFIED.
- **Not found:** the attempt is FAILED with `READBACK_NOT_FOUND`. That is safe to retry, because the provider never recorded the key.

A read-back that does not match the request hash fails the attempt.

## What ships

- **`DryRunProvider`** implements the whole contract, including idempotent dedup, read-back and withdrawal. The scheduler gives it the tenant's durable sandbox (`persistence/publication_sandbox.py`, table `action_sandbox_effects`), so the read-back comes from storage and any process can repeat it. A dry run proves the path. It **does not** move the content item to PUBLISHED, and its event says `dry_run: true`.
- **The live provider registry ships empty.** `AMC_PUBLICATION_MODE=live` resolves to no provider unless reviewed code registers one, and production config already rejects `live`.
- `GET /projects/{id}/publications` lists attempts and receipts and reports `DRY_RUN_ONLY` while no live provider exists.

## Live eligibility

`GET /projects/{id}/publications` returns `live_eligibility` for each channel the project has content for. It is separate from readiness: an entry can be ready for a dry run while its channel cannot publish.

| Requirement | Met when |
|---|---|
| `MODE` | `AMC_PUBLICATION_MODE=live` (production configuration rejects this) |
| `PROVIDER` | a reviewed live provider is registered |
| `QUALIFICATION` | that provider passed every check of `distribution.qualify_provider` |
| `DESTINATION` | the account it publishes to is named; the dispatch permit records it |
| `SCOPES` | every required scope is granted |
| `RATE_LIMIT` | a daily limit is set; at most that many sends in any 24 hours to that destination, across all tenants and workers. The place is taken just before the call, under one lock per account; a job without a place waits and uses no retry |
| `CHANNEL_RULES` | at least one content kind on the channel has verified text rules (below) |
| `CONSENT` | the channel is public. Email, SMS, WhatsApp and push never pass, because no consent records exist |
| `MONITORING`, `RECOVERY`, `REVIEW` | a reference to each is recorded |

All but `MODE`, `PROVIDER`, `QUALIFICATION` and `CHANNEL_RULES` come from a `distribution.LiveProfile` that reviewed code registers next to the provider. None ships, and no setting or request can create one. `resolve_provider` refuses a live channel while any is missing. Live also refuses content nobody has written yet (`CONTENT_NOT_AUTHORED`) and paid placements (`PAID_PLACEMENT_NOT_AUTHORIZED`).

`qualify_provider` drives the contract against the provider's own **sandbox**: an unknown key is absent, invalid content is refused, sending twice makes one post, the read-back matches, and withdrawal really removes it. It refuses to run against a live provider.

### Channel text rules

`agency/project_os/channel_rules.py` is the only place a channel limit is written. The advice given to writers and the check before dispatch both read it. Each channel and content kind is one of:

- `LIMITED`: numeric limits, each with its unit, the official page it came from and the day it was read (2026-12-22).
- `NO_TEXT_LIMIT`: the reason is recorded (the organization's own site; email).
- `UNKNOWN`: nobody has verified it. Live is blocked with `CHANNEL_RULES_UNKNOWN:<channel>`; a dry run continues and the calendar entry carries the same code in `warnings`.

| Channel | Rule | Source |
|---|---|---|
| x | 280 weighted characters per post (link 23, emoji 2) | twitter-text `config/v3.json`; counting checked against its published `conformance/validate.yml` |
| linkedin | 3,000 characters | Microsoft Learn, UGC Post API |
| instagram | caption 2,200 characters, 30 hashtags, 20 mentions | Meta, IG User Media |
| threads | 500 characters, an emoji counts as its UTF-8 bytes | Meta, Threads posts |
| tiktok | video caption 2,200 and photo title 90 / description 4,000 UTF-16 units | TikTok Content Posting API |
| youtube | title 100, description 5,000 characters | YouTube Data API discovery document |
| pinterest | title 100, description 800, alt text 500 characters | Pinterest API description v5 |
| bluesky | 300 graphemes and 3,000 bytes per post | `app.bsky.feed.post` lexicon in `@atproto/api` 0.34.3 |
| email, newsletter | no limit; subject 60 and preheader 100 are advice that only warns | house style |
| web, blog | no limit | own site |
| facebook, sms, whatsapp, push | `UNKNOWN` | the Facebook Page feed reference states no text limit; the others depend on a gateway nobody has chosen |

Content kinds a rule was not verified for (for example a LinkedIn article) are `UNKNOWN` on that channel. When a draft does not say which text is the caption, live is blocked with `CHANNEL_TEXT_NOT_CHECKED:<channel>:<field>` and a dry run warns. An empty caption can be stated as `caption: ""`.

Names are matched without regard to case, and `twitter`, `ig`, `fb`, `yt` and `website` are accepted; stored content is not rewritten. Where a platform says only "characters", UTF-16 units are counted, which is never lower than the other readings. A bare `name.word` in an X post counts as a link or as its own length, whichever is more, because X's list of domain endings is not bundled.

To add a channel or change a limit: read the official page, then edit the registry with the URL and date.

## Activating a real provider: EXTERNAL_ACTIVATION_REQUIRED

1. Implement `PublicationProvider` for one channel. `publish` must accept and honour the idempotency key; `verify` must look the key up on the provider side.
2. Add contract tests in the style of `test_project_content_calendar.py::_FakeLive`. Cover:
   - publish, then verify;
   - uncertain, then found;
   - uncertain, then not found;
   - a read-back mismatch.
3. Cover the operational controls listed in `production-activation.md` §11:
   - OAuth and least-privilege scopes;
   - token rotation and rate limits;
   - allowlists and the kill switch;
   - reconciliation.
4. Run `qualify_provider` against the provider's sandbox, and record the result in a `LiveProfile`.
5. Register the provider in `publishing._LIVE_PROVIDERS` and the profile in `publishing._LIVE_PROFILES` through a reviewed change, then lift the production readiness rule for that channel.

## Paid media: IMPLEMENTED_FAIL_CLOSED

`POST /projects/{id}/paid-media/plan` produces a plan with:

- objective, offer, audiences and channels;
- campaign architecture (ad groups per channel × audience);
- a creative matrix;
- tracking (a UTM template);
- budget with even pacing;
- frequency cap and creative-fatigue cadence (labelled `PLANNING_DEFAULT`);
- experiments.

It also shows the future mutation sequence and where each step stands:

```
PLAN (COMPLETE) → ACCOUNT_RESOLUTION → EXACT_MUTATION_PREVIEW → BUDGET_AUTHORIZATION (request-only ledger)
→ HUMAN_APPROVAL (required) → IDEMPOTENT_PROVIDER_WRITE → READBACK → RECONCILIATION → RECEIPT → ANALYTICS
```

Every step after PLAN is `NOT_AVAILABLE`. `spend_authority_granted` is always `false`: no planner or LLM output grants spend. Budget requests still go through the existing `/operations/spend/authorizations` ledger, which records requests and never executes them. `analyze_delivery` recommends changes only from *observed* delivery rows. With no rows it reports `NO_OBSERVED_DATA`.
