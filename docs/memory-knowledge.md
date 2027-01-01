# Memory, KnowledgeOps and governed self-improvement

## Memory scopes

| Scope | Holds | Allowed authority |
| --- | --- | --- |
| M0_AGENCY | tenant-wide reusable workflows, templates, benchmarks | WORKING_CONTEXT |
| M1_BRAND_CANON | approved brand truth (must cite its source, e.g. a `brand_core` version) | BRAND_CANON |
| M2_PROJECT | requirements, decisions, open questions | APPROVED_PROJECT_DECISION, WORKING_CONTEXT |
| M3_CONVERSATION | thread-scoped instructions and references | WORKING_CONTEXT |
| M4_EVIDENCE | sources, claims, freshness, rights | VERIFIED_EVIDENCE, WORKING_CONTEXT |
| M5_PERFORMANCE | observed measurements | VERIFIED_EVIDENCE, WORKING_CONTEXT |
| M6_LEARNING | quarantined learning signals | LEARNING_SIGNAL |

Authority order: **BRAND_CANON > APPROVED_PROJECT_DECISION > VERIFIED_EVIDENCE > WORKING_CONTEXT > LEARNING_SIGNAL**.

- A scope can only hold the authority classes listed for it. A conversation can never mint brand canon.
- A write with *lower* authority than the active record for the same subject is **QUARANTINED**, never applied silently.
- A write with the same or higher authority supersedes the previous record.
- Resolution (`GET /projects/{id}/memory/resolve`) returns the highest-authority fresh record. It also reports every shadowed and stale alternative.
- At equal authority, project memory beats tenant-wide M0 memory. M0 only fills gaps.
- Writing BRAND_CANON or APPROVED_PROJECT_DECISION, promoting memory, and writing agency-wide M0 memory all require an approver role.
- **Canon and approved decisions take two people.** Someone proposes the fact as `M2_PROJECT` / `WORKING_CONTEXT`, and a different approver promotes that exact record. Promoting to `BRAND_CANON` writes it in the `M1_BRAND_CANON` scope, and the proposal must cite its source. Writing either authority directly through `/memory` counts as proposing and approving at once, so it is refused. A proposal that was already decided or replaced returns `409`; promoting one also closes the older proposals for that subject.
- **Verified evidence takes two people as well.** In `M4_EVIDENCE`, someone records the evidence as `WORKING_CONTEXT` and a different approver promotes it to `VERIFIED_EVIDENCE`. `knowledge:*` records come only from source review: they can't be written or promoted through `/memory` (`409`), so a source below the score floor can't become verified that way. `M5_PERFORMANCE` is unchanged: it is verified by the confirmed measurements it must cite and match.
- `promoted_from` and `promoted_by` are filled in only by promotion. A body that contains either is refused (`422`), in every scope.
- Two operator switches stay with one approver, because they are safety and licence records rather than work someone made: pausing a render engine (`render.quarantine.*`) and recording a render licence (`render.license.*`), each through its own route.
- **Isolation:** M1–M5 are never visible outside their project. Portfolio views carry counts only.

## KnowledgeOps

```
DISCOVER → FETCH → SANITIZE → INJECTION_SCAN → RIGHTS_CLASSIFY → CLAIM_EXTRACT
→ DATE/FRESHNESS → DEDUPE → TRIANGULATE → CONTRADICTION_CHECK → EVIDENCE_SCORE
→ CAPSULE → REVIEW → PROMOTE
```

`POST /projects/{id}/knowledge` runs the stages from SANITIZE through REVIEW on text the caller has already fetched.

**Research execution** (`agency/project_os/research.py`, `persistence/project_research.py`) connects acquisition to these stages without a new store:

- `POST /projects/{id}/research/questions` records a research question (M2 memory, `research.question:<id>`): area, text, `consequential`, or a stated `not_applicable_reason`.
- `POST /projects/{id}/research/acquire` fetches one public page through the existing restricted broker (`agency/obscura_egress.retrieve`: HTTPS 443, public IPs only, pinned connection per hop, robots.txt, 256 KiB, 8 requests, killable subprocess). It is **off** unless `AMC_OBSCURA_PUBLIC_ENABLED=1`; off returns `503 PROVIDER_GAP` and writes nothing. Extraction is stdlib `html.parser` (scripts, styles, iframes, `<head>` dropped); the bytes must match the broker's SHA-256 or the source is refused. The result goes through KnowledgeOps unchanged, so unknown rights stay `SUMMARY_ONLY` and the body is never stored.
- `POST /projects/{id}/research/sources` records lawful `IMPORTED` (user-reported) or `FIXTURE` (synthetic) text. A FIXTURE capsule is `SYNTHETIC` everywhere and never supports a question or a decision.
- Every acquisition writes a receipt (M4 memory, `research.acquisition:<item>`): method, final URL, retrieval time, source SHA-256, robots check. The generic memory route refuses that prefix, so a receipt cannot be forged.
- `GET /projects/{id}/research` reports each question as SUPPORTED / PROVISIONAL / UNRESOLVED / NOT_APPLICABLE and `release_blocked` while a consequential question lacks VERIFIED evidence (promoted, score ≥ 0.6, uncontradicted, not synthetic, same project). An empty plan is blocked too.
- `POST /projects/{id}/strategy/decisions` records a decision **proposal** citing `knowledge:<item>` refs. It becomes `APPROVED_PROJECT_DECISION` only through the existing approver promotion, and `write_memory` refuses that authority for `strategy.decision:*` unless every cited ref is VERIFIED in this project. The person who proposed a decision cannot approve it, and writing an approved decision directly through `/memory` counts as doing both, so it is refused. `GET …/strategy/decisions/{key}/lineage` walks decision → capsule → receipt → source and the questions citing it.

In practice unlicensed public text scores 0.4 alone; only corroboration by an independent source lifts it over the floor.

- **Injection scan:** prompt-injection patterns reject the source outright.
- **Rights:** open licences and licensed sources keep short claims. A source with unknown rights is kept as `SUMMARY_ONLY` (claims only). For a source whose rights prohibit copying (`PROPRIETARY_NO_COPY`), no text is kept at all. The source body is never stored; at most 20 claims of up to 280 characters each are. This is the design corpus's provenance rule applied to research.
- **Freshness windows** by domain: provider cost 30 days, models 60, social 90, search 120, and so on.
- **Triangulation and contradiction** compare claims against the tenant's existing knowledge, using token similarity plus a negation check.
- **Evidence score** is deterministic, in the range 0–1:
  - +0.2 base;
  - +0.2 if rights are known;
  - +0.2 if fresh;
  - up to +0.3 for corroboration;
  - −0.3 if any claim is contradicted.
- **REVIEW → PROMOTE** is a human decision by an approver who did not add the source themselves (they may still reject it). Who added it is the author of its first `research.acquisition:<item>` receipt; a source without one cannot be accepted, only rejected and added again. A promoted item becomes M4 evidence memory: VERIFIED_EVIDENCE only when the score is at least 0.6, otherwise WORKING_CONTEXT.

## Governed self-improvement

The compiled-agency `LearningLedger` is now persisted (`learning_signals`). Each tenant's hash chain is replayed from the database, and every append goes through `LearningLedger.append`. The quarantine rules are therefore exactly the ones the planner already enforced:

- Signals may target only the permitted heuristic categories: routing ranking, context requirements, dependency templates, validator selection, estimation hints, tool-reliability recommendations and validated templates.
- A signal aimed at a protected class becomes a `GOVERNANCE_PROPOSAL`. The protected classes are: permissions, N1 ownership, N2 lifecycle, N3 authority, approval requirements, security, privacy, legal, provider permissions, secrets and governance thresholds.
- A signal without evidence is `REJECTED`.

Promotion flow (`/learning/promotions`):

```
SIGNAL → QUARANTINE → DATASET → BASELINE → SHADOW_TEST → DIGITAL_TWIN
→ REGRESSION_COMPARISON → GOVERNANCE_PROPOSAL → HUMAN_APPROVAL
→ VERSIONED_PROMOTION → MONITOR (→ ROLLBACK)
```

- Every stage needs evidence, and the server records who supplied it.
- A signal enters only while all its evidence is confirmed (`evidence:<id>`) and not synthetic.
- SHADOW_TEST, DIGITAL_TWIN and REGRESSION_COMPARISON need `passed: true` or `passed: false`. `false` ends the promotion; anything else is refused.
- REGRESSION_COMPARISON also needs `held_out_refs`: at least two confirmed cases the signal does not cite, one of them from another project, all in projects the caller may open.
- HUMAN_APPROVAL needs `approved: true` or `false` from an approver who neither started the promotion nor recorded a stage. VERSIONED_PROMOTION and ROLLBACK need an approver.
- MONITOR can repeat; earlier observations stay under `earlier`.
- Protected targets can never enter the flow.
- A promotion is a *recorded, versioned decision*. Applying the tuned heuristic is still an operator action. Nothing in the flow mutates runtime policy.

`GET /projects/{id}/learning/post-mortem` is the AutomatedPostMortem. It reports measured operational facts:

- event counts;
- revisions per artifact;
- approval rate;
- QA blocks;
- publication attempts;
- job outcomes.

Campaign performance stays `UNKNOWN_NO_OBSERVED_METRICS` until a confirmed measurement exists. It then reads `OBSERVED_SEE_MEASUREMENTS`.

The ledger and M0 agency memory are read by the whole tenant. Text that contains personal data, a credential, or the name of one of the tenant's projects or brands is refused.

## Measurements and improvements

| Route | What it does |
|---|---|
| `POST /projects/{id}/measurements` | Records a number from a named source, with its dates, scope and what it cannot show. An approver's entry is confirmed; anyone else's waits for one |
| `GET /projects/{id}/measurements` | Marketing results per window and scope, and the system's own telemetry, kept apart. Missing is `NOT_MEASURED` with a reason |
| `POST /projects/{id}/improvements/derive` | Applies the rules to what is measured now. An open rule proposal goes away when it no longer applies |
| `POST /projects/{id}/improvements` | A person's proposal; it must cite confirmed measurements of this project |
| `POST /projects/{id}/improvements/{candidate}/review` | An approver other than the proposer accepts or dismisses it, against the `content_hash` they were shown |

Candidates and reviews are M6 learning memory, so they can never become a decision. Accepting records the review and names the next step. Accepting a capability improvement also quarantines one learning signal, in fixed words. 

M5 performance memory can claim `VERIFIED_EVIDENCE` only for figures its cited measurements show (`persistence/performance_claims.py`):

- Each figure is named and valued as in `GET /measurements`: a recorded input (`conversions`) or a KPI (`acquisition.conversion_rate`, which needs every input it is worked out from).
- All figures come from one window and scope. The body may repeat `window`, `scope` and `experiment_id`, and they must match.
- Only current, confirmed, non-synthetic measurements of the same project count. A corrected number no longer does.
- Anything else, such as a comment or another metric, belongs in a `WORKING_CONTEXT` note. Promoting a note runs the same check.
- The check runs again on every read. When the cited period and scope now show another number, or none, the record comes back with `outdated: true`. Resolution then lists it as stale instead of returning it, and any new record for the subject may replace it. Recording the same number again changes nothing, and neither does a correction nobody has confirmed.
- Mission Control shows these figures under **Results & Improvements → Saved figures**: `Verified`, `Outdated` (its measurements no longer show it) or `Expired` (`fresh_until` has passed). A confirmed marketing result can be saved from the list below it, one KPI for one period and scope (`performance.<kpi>.<window>.<scope>`). An outdated or expired figure can be replaced in place when every figure in it has a confirmed result for the same period and scope; a future `fresh_until` is kept and a passed one is dropped. Recorded inputs (`conversions`), experiment lifts and records without a period and scope are still saved and replaced through the API.
- `POST /projects/{id}/memory/{memory_id}/withdraw` (`reason`, 3 to 500 characters) takes a verified figure out of use when there is no right number yet. In Mission Control it is **Withdraw…** on the figure. Anyone who may save a figure may withdraw it. The record becomes `INVALIDATED` and stays in the project, the figure it had replaced does not come back, and the project history says who withdrew it and why. A figure already withdrawn or replaced answers 409. If the measurement itself is wrong, record the corrected number too: until then the same figure can be saved again, after a warning.
- `GET /projects/{id}/memory/withdrawals` lists withdrawn figures, newest first, with who withdrew them, when and why. Mission Control shows that beside a result with the same number, period and scope, and asks for a second press before saving it again. The number stays listed after that. The API itself does not refuse it.
- Saving the same content again after `fresh_until` has passed stores a new record; before that date it is a duplicate.

## Growth experiments

`GrowthExperiment` records the hypothesis, target metric, segment, intervention, assets and sample requirement. When an experiment is concluded:

- An *observed* result with an `evidence_ref` is required. ADOPT and REJECT need the ref to be this experiment's own confirmed `experiment_lift` measurement with the same lift and sample size; otherwise the decision is `INCONCLUSIVE` and `decision_reason` says why.
- It can be concluded once.
- Below the sample requirement the decision is `INCONCLUSIVE`, whatever the reported lift.
- The conclusion appends a quarantined learning signal that carries the outcome and none of the experiment's own words.
- Observed performance is kept separate from creative scores.
