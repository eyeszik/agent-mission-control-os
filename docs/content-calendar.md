# Content operations, calendar and scheduler

## One verified fact core, many derivatives

A **ContentAtom** is a versioned set of claims. Each claim carries its evidence refs and a verification state: `VERIFIED`, `UNVERIFIED` or `CONTRADICTED`. Derivatives are built from the atom, never written free-hand:

```
ContentAtom → article · email · newsletter · carousel · social post · thread · video script
            · short video · reel · story · podcast · FAQ · landing section
            · AI-search answer · paid creative
```

`derive_variant` (in `agency/project_os/content.py`) produces the channel-native *structure* for each format: the sections it must contain, which claims feed each one, and channel constraints such as X's 280 characters or the 60-character email subject. It calls no LLM. Copy and creative roles fill the structure under their N3 contracts.

Rules:

- A derivative may cite only claims that exist in the atom version it came from (`assert_lineage`), so the claim → evidence chain survives every transformation.
- Contradicted claims are never used.
- **AI-search answers and paid creative use VERIFIED claims only.**
- A derivative that uses an unverified claim, or a claim without evidence, carries a release blocker. It can be drafted and reviewed, but `READY` and `SCHEDULED` are refused.
- `GET /projects/{id}/content/atoms/{atom}/exhaustion` is the **ContentExhaustionMap**: which claims and formats have been used, and which have not.

Each content item is registered in the N4 registry under its kind's N1 type (`CONTENT_KIND_ARTIFACT`; for example `article → copy_variant/copy` and `reel → media_asset/creative`), so content is part of the one artifact graph.

## Lifecycle

```
IDEA → PLANNED → IN_PRODUCTION → REVIEW → APPROVED → READY → SCHEDULED → DUE
     → PUBLISHING → PUBLISHED → VERIFIED → MEASURED → REFRESH_DUE → ARCHIVED
```

- **Entering APPROVED is an approval decision.** It requires an approver role, and the item's creator cannot approve it. This uses the same separation-of-duties check as run approvals.
- `READY`, `SCHEDULED`, `DUE` and `PUBLISHING` require `approved_version == version`.
- Any edit bumps the version, returns the item to `IN_PRODUCTION`, and cancels its pending jobs, so a stale approval can never be published.
- `DUE` through `VERIFIED` are entered only by the scheduler and the publication worker, never by a button in the UI.

## Calendar

`POST /projects/{id}/calendars/{cal}/plan` materializes open slots from cadences (channel, kind, posts per week, weekdays and hour). It supports horizons of **14, 30, 90, 182 and 365 days**. Re-planning is idempotent: the same calendar, channel and time never produce a duplicate slot. Fractional cadences accumulate, so 0.5 a week becomes one slot every other week.

Every stored time is UTC. A time given with an offset is converted, and a calendar's `timezone` must be a real IANA zone; it is used to show local times. Cadence hours are UTC.

### Reading it

`GET /projects/{id}/calendar/entries` returns the scheduled work in due order (`start`, `end`, `include_closed`, `limit`, with `truncated`). Each entry carries the content item, campaign, channel, artifact version, direct dependencies with their status, approval, idempotency key, UTC and local time, publication state and **readiness**:

- `READY`: the scheduler would run it when due. `publication_mode` says what running means; in `DRY_RUN` nothing is published.
- `BLOCKED`: `readiness_reasons` lists every failing gate. The tick uses the same function, so the view and the tick cannot disagree about the same facts. Readiness is judged at the due time, so evidence that expires before then already shows as `EVIDENCE_STALE`.
- `CLOSED`: the job has started, finished or was cancelled.

Content created with `depends_on` (project artifact ids such as a brand book, tokens or an image) is linked in the artifact graph. When one of those is invalidated, for example by a genome or research revision, the entry becomes `BLOCKED` and the scheduler refuses it. Only links that were declared are tracked.

### Editing it

Only work that has not started (`PENDING` or `BLOCKED`) can be edited.

- `POST /projects/{id}/scheduled-jobs/{job}/move` takes `expected_due_at` (the time the operator was shown; 409 if it changed) and either `scheduled_for` (future, with an offset) or `slot_id` (same channel). The approval stays, because the content version is unchanged.
- `POST /projects/{id}/scheduled-jobs/{job}/cancel` frees the slot and returns approved content to `READY`.
- `POST /projects/{id}/scheduled-jobs/{job}/reschedule` moves a `BLOCKED` job to the next open slot, chosen by `adaptive_reschedule`. The scheduler never moves work on its own.

A freed slot (`released`) can be used again. Scheduling the same version at a time that was cancelled brings that job back; at a time that already ran it is refused, because the job would never run again.

## Scheduler

There is **one scheduler**: `scheduled_jobs` driven by `run_scheduler_tick`. Publish jobs, evergreen REFRESH jobs and CRM LIFECYCLE jobs are all rows in it.

Each due job is processed in this order:

1. **Dependency check:** neither the item's artifact nor an artifact it directly depends on may be invalidated, archived or under review.
2. **Evidence and freshness check:** `evidence_fresh_until` has not passed and there are no release blockers.
3. **Rights check:** required for image, video and audio, or for any item with a rights reference. Expired or missing rights block.
4. **Exact approval check:** the approval is bound to the current version.
5. **Client status:** work is held with `CLIENT_NOT_ACTIVE:<status>` while the project's client is being offboarded or is archived. This is checked again, with the client locked, in the transaction before a post is sent. When the client is active again, later posts go out as planned. One whose time has passed stays held with `DUE_BEFORE_CLIENT_RESTORED` until someone moves it. Taking a post down is always allowed.
6. **Incident freeze:** a system, tenant or project freeze (`/actions/freezes`, `AMC_ACTIONS_FREEZE`) blocks every job. Reading back work that was already sent continues.
7. **Channel limits:** text over its channel's limit blocks with `CHANNEL_LIMIT:<channel>:<field>:<size>><limit>`. Unverified channels and house advice appear in the entry's `warnings` and do not block a dry run ([rules](publishing-providers.md#channel-text-rules)).
8. **Provider availability:** `AMC_PUBLICATION_MODE` must not be `disabled`. A live channel must also meet every live requirement and its daily limit ([`publishing-providers.md`](publishing-providers.md)).
9. **Compare-and-set claim:** `PENDING|BLOCKED → ENQUEUED`, only if the due time is still the one the tick read. Overlapping ticks cannot both claim a job, and a job moved meanwhile is not delivered early.
10. **Trust-kernel outbox enqueue,** then the `OutboxDispatcher`.
11. **Adapter:** see [`publishing-providers.md`](publishing-providers.md).
12. **Read-back, reconciliation and receipts.**

A failing gate leaves the job `BLOCKED` with its reasons and records a `QA_BLOCKED` event. The next tick re-evaluates it, so granting the missing approval unblocks the job without rescheduling.

### Leases and recovery

A claimed job is `ENQUEUED`, and that claim is a lease (`persistence/scheduled_claims.py`): `attempts` is the fencing token and `updated_at` is the lease clock. The lease lasts `AMC_JOB_LEASE_SECONDS` (default 900) and is renewed by a heartbeat and by every write. Each tick first takes over jobs whose lease ran out. The stored publication attempt decides what happens:

| Recovered phase | Stored attempt | What the next worker does |
|---|---|---|
| `NOT_STARTED` | none | Checks every gate again, then starts over |
| `INTERRUPTED_BEFORE_COMMIT` | `SPEC` to `APPROVED` | Same: nothing was sent |
| `EFFECT_UNCERTAIN` | `EXECUTING`, `UNCERTAIN` | Reads back by idempotency key; never sends again |
| `COMMITTED_WITHOUT_RECEIPT` | `READBACK` | Reads back and records the observation |
| `VERIFIED` | `VERIFIED` | Closes the outbox message and the job |
| `FAILED` | `FAILED`, `BLOCKED` | Closes the job as failed |

- **One exception.** A dry run the sandbox never recorded may repeat its "send", because it has no effect.
- **Retries.** A job without a final outcome is released with `RETRY_PENDING:<phase>` and retried after 30 s, then 120 s. After three claims it ends `FAILED` with `RETRIES_EXHAUSTED:<phase>`. If something may have been sent, the attempt keeps its unknown state and an `AMBIGUOUS_EXTERNAL_RESULT` recovery case is opened for a person.
- **Replaced workers.** A worker that lost its claim cannot record progress or reach the send step (`CLAIM_LOST`).
- **Guarantee.** Local commits are not duplicated. External effects are **not** exactly-once: a provider must honour the idempotency key and answer read-backs truthfully.
- **Order.** New work runs before blocked work, and blocked work is revisited oldest look first. A job that raises is reported as `ERROR` and does not stop the tick.

Start the scheduler continuously with `infra/run/amc-worker.sh`; see [`operations-runbook.md`](operations-runbook.md).

**Refresh jobs** (the EvergreenRefreshEngine) move a VERIFIED or MEASURED item to `REFRESH_DUE`.

**CRM journeys** (`POST /projects/{id}/journeys`) cover:

- welcome, onboarding, education
- abandoned cart, purchase, post-purchase
- cross-sell, upsell
- retention, win-back, referral
- renewal, feedback, customer success

Each step is a LIFECYCLE job that delivers an approved content item through the same gate and publication path. Behavioural triggers are recorded on the step, but nothing evaluates customer behaviour yet. Nothing is sent: the path is dry-run until a reviewed provider exists.

## Content supply forecaster

`POST /projects/{id}/forecast` takes:

- horizon and cadences;
- brands and campaigns;
- approval batch size;
- research refresh interval;
- optional **observed** unit costs.

It returns:

- items by kind and by category (articles, emails, posts, videos, graphics, landing pages);
- master assets and channel derivatives;
- approval batches and research refreshes;
- generation workload;
- cost.

A kind without an observed unit cost reports `UNKNOWN`, and so does the total. No price is invented.
