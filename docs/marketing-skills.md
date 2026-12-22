# Marketing methods (pinned upstream `marketingskills`)

`services/langgraph/agency/skills/marketing/` imports the 53 marketing methods of
[`coreyhaines31/marketingskills`](https://github.com/coreyhaines31/marketingskills)
(release 2.14.64, commit `90606af73c0848bc7d86e011a2e305c83961e0b3`, MIT,
Copyright (c) 2025 Corey Haines) as **governed procedure**: pinned, hash-verified,
routed deterministically, loaded only when selected, and dispatched only through
the existing N3 capability gate. It adds no workflow engine, approval store,
artifact store, scheduler or provider. Method text never grants authority.

It is reachable from the CLI, five project routes, the **Marketing Methods**
page in Agency OS and, when a run asks for it, the live campaign pipeline.

It follows the RoleOS import (`agency/compiled/role_sources.py`): one
disposition per source file in a hash-sealed ledger, procedure bodies not
vendored, just-in-time loading after re-hashing, injection screening.

## What is committed

| File | What it is | Rebuilt by |
| --- | --- | --- |
| `data/source_lock.json` | Trusted pins: upstream commit, release, file count (957), bytes (8,295,642), license digest, PACI archive digest (`de6e630f…1b5`) | hand, on upgrade |
| `data/source_disposition.json` | One record per upstream file: SHA-256, git blob SHA-1, size, mode, disposition, load policy, injection flags | `marketing-skills ledger` |
| `data/method_overlay.json` | **AMCOS policy, not upstream**: gating N3 capability, phases, structured inputs, identity requirement per method | hand |
| `data/method_registry.json` | 53 entries derived from each `SKILL.md` frontmatter, headings, reference names and upstream example prompts, plus the overlay | `marketing-skills registry` |
| `data/routing_cases.json` | 627 upstream-labelled trigger cases (171 tuning, 456 holdout) + 53 AMCOS structural missing-input cases | `marketing-skills cases` |
| `data/acceptance.json` | Frozen thresholds, committed alone before the router existed (commit `b3cbbac`) | never by tooling |
| `data/blind_cases.json` | Two seeded draws of prompts no routing code had used, plus a tuning draw | `marketing-skills blind-set` |
| `data/background_terms.json` | Word counts from permissively licensed text, for the domain gate | `marketing-skills blind-set` |
| `data/acceptance_blind.json` | Frozen thresholds for the unseen draws; no bar is lower than the holdout's | never by tooling |
| `data/UPSTREAM_LICENSE` | Upstream MIT notice, byte-identical to the pinned `LICENSE`. It ships because the registry and cases carry upstream descriptions and example prompts. | copied on upgrade |

All of these files load through `strict_json_loads`, which refuses duplicate
object keys. Last-wins parsing could otherwise carry a shadowed value past an
intact seal.

Procedure bodies and references are not in the repository. Set `AMC_MARKETING_SKILLS_SOURCE` to
the pinned PACI ZIP (or an extracted upstream tree) to load procedure text.
Without it, routing still works from the registry, and every procedure loads as
`SOURCE_UNAVAILABLE`. Text is never invented.

## Disposition of the 957 files

| Disposition | Count | Load policy |
| --- | ---: | --- |
| `RUNTIME_METHOD` (`skills/*/SKILL.md`) | 53 | `JIT_ON_SELECTION`, re-hashed |
| `ON_DEMAND_REFERENCE` (method references/assets, provider docs) | 521 | `JIT_ON_REQUEST`, only for a selected method |
| `REVIEWED_ADAPTER_CANDIDATE` (`tools/clis`, `aisa`, `composio`) | 78 | `NEVER_EXECUTE` |
| `EVALUATION_FIXTURE` | 255 | `REVIEW_ONLY` |
| `TOOLING` | 34 | `NEVER_EXECUTE` |
| `UPSTREAM_METADATA` (plugin manifests, README, upstream `AGENTS.md`/`CLAUDE.md`) | 15 | `NEVER_LOAD_AS_INSTRUCTION` |
| `LICENSE` | 1 | `RETAIN` |

Five files carry injection markers. None is a runtime method. The two in loadable
classes are quarantined: `skills/ad-creative/assets/creative-review-template.html`
(`script_injection`) and `tools/integrations/adeli.md` (`secret_exfiltration`).
All 72 executable files are `NEVER_EXECUTE` or `REVIEW_ONLY`.

The handoff's `source-disposition.csv` was advisory, and the ledger is
authoritative. The two agree on 72 adapter files and differ on 11 others:

- The ledger classes the 5 executable scripts under `skills/*/scripts/` as
  `TOOLING`. The CSV calls them adapters.
- The ledger classes 6 `tools/aisa` and `tools/composio` documents as
  `REVIEWED_ADAPTER_CANDIDATE`. The CSV calls 4 of them archive-only and 2
  (`tools/aisa/evals/*`) offline evaluation.

So the CSV has 77 adapter files where the ledger has 78, and 257 evaluation
files where the ledger has 255.

## Routing

`route_marketing_methods(RoutingRequest)` applies hard filters first and reports
each exclusion with a reason code:

* `AUTHORITY`: the N3 role must hold the method's capability.
* `PHASE`: the method must be allowed in the requested phase.
* `IDENTITY`: brand-voiced methods need an approved identity. Unknown is not approved.
* `INPUT`: an explicitly absent required input excludes the method. Unstated inputs leave it eligible as `INPUTS_UNVERIFIED`, never `READY`.

It then ranks what survives with BM25 over each method's own scope (upstream
"For X, see Y" handoffs are removed and kept as exclusions), name, headings,
reference names and upstream example prompts. There is no model call, and
identical requests route identically. A handoff is never a prerequisite, so
every entry's `dependencies` is empty: upstream declares none, and no dependency
filter is applied. If the best match is filtered out, the
router reports why (`NO_ELIGIBLE_METHOD`, `MISSING_INPUT`,
`IDENTITY_NOT_APPROVED`) instead of substituting a weaker method. It abstains
(`NO_MATCH`) below a score of 8.0, with fewer than 2 distinctive shared terms,
or when the domain gate says the request does not read as marketing.

The domain gate (`domain.py`) exists because BM25 adds up matched terms, so any
long request collects a confident-looking score. It takes the mean, over the
known words of a request, of how much likelier each word is in the method text
than in ordinary text, and abstains below -0.2. It is a heuristic over word
counts: some long technical requests that share marketing vocabulary still pass.

Research and strategy methods do not require identity, so discovery
(`customer-research`, `competitor-profiling`, `product-marketing`, …) runs
before identity approval. Copy, creative, email, SMS, PR and sales methods
(13 in total) do require it.

## Identity, tenant and project

No caller can assert them. `identity.server_grant(principal, project_id,
brand_id)` authorizes the principal against the project through the VNEXUS
service and reads the identity with `vnexus.production.approved_projection`. The
result is a `ServerGrant`; a method handler refuses any other value. A client
that sends `identity_ready` gets a 422. The CLI's `context` command builds its
grant for the local operator only (`AMC_AUTH_MODE=local`).

## Dispatch and context

`dispatch_marketing_method(role_id, method_id, payload)` calls
`dispatch_skill(..., registry=MARKETING_SKILL_REGISTRY)`. This is the
dispatcher's own capability check against a marketing-only table, so the 53
method skills are not in the global `SKILL_REGISTRY` and do not change the ACE
v12 action catalog. Every method skill is `PURE` with no provider. It returns
progressively assembled context: registry metadata, then the selected
`SKILL.md`, then explicitly requested references owned by that method, then the
grant's approved identity (recorded by hash, as data), then the output contract
(the N1 artifact type its N3 role produces).

Context use for `copywriting` alone is 18,615 bytes. With its
`references/copy-frameworks.md` it is 33,014 bytes. Loading all 53 methods
would take 884,316 bytes, and the full collection 8,295,642.

## Routes, briefs and the page

| Route under `/projects/{project_id}/marketing/` | Does |
| --- | --- |
| `GET methods` | The catalog, the roles that may use each method, and whether procedure text is configured |
| `POST route` | Previews the match for an objective. Writes nothing |
| `POST briefs` | Saves a **method brief**: role, methods, identity hash, procedure hashes |
| `GET briefs`, `GET briefs/{artifact_id}` | Lists and reads them; a detail says whether its identity is still current |

A brief is a Project OS artifact (subtype `marketing_method_brief`), so it has
versions and shows in project activity; the same inputs reuse it. The objective
is redacted before it is stored. The **Marketing Methods** page in Agency OS
(`/agency`) covers all of this. A brief generates, approves and publishes
nothing.

## Campaign runs

`POST /agency/runs` takes an optional `method_brief_ids` (at most 4); the
Mission Control campaign form lists the usable briefs. Without it a run is
unchanged.

* Only stages that call a model can use a method: `brand_strategy`,
  `creative_concepting`, `copywriting` and `design_brief`. So only briefs for
  `brand_strategist`, `creative_director`, `copywriter` or `design_lead` are
  accepted, which reaches **15 of the 53 methods**. Others are refused with a 422.
* Each brief is checked before anything is reserved (foreign or unknown: 404;
  identity changed since the brief: 409) and pinned in run metadata.
* A stored brief is not proof that those rules ran: the generic artifact routes
  can write one. At pin time a method that needs an approved identity needs a
  server-resolved one whatever the document claims (409), and a brief with more
  methods than creation allows is refused (422). The brief list skips a document
  it cannot read.
* With `AMC_EXECUTION_MODE=background` the create answer is `queued` and has no
  results. The campaign form reads the run until the worker has finished it, and
  the approval panel does the same for delivery. It stops after ten minutes; the
  run itself is unaffected.
* At its stage the procedure is re-read, re-hashed against the brief, and added
  to the prompt as advisory data, capped at 8,000 characters per method.
* The run reports `method_guidance` per method: `APPLIED` only when a provider
  answered with the procedure in its prompt; otherwise
  `NOT_APPLIED_DEGRADED`, `SOURCE_UNAVAILABLE`, `CHANGED_SINCE_BRIEF` or
  another refusal. The records are bound into the approval subject hash and
  appear on the stage's `node_complete` event.

## Measured routing evaluation (G03)

Thresholds were frozen before the runs they govern.

| Frozen cases | Rule | Observed | Status |
| --- | --- | ---: | --- |
| dev top-1 accuracy | ≥ 0.70 | 0.764 | PASS |
| dev top-3 recall | ≥ 0.85 | 0.859 | PASS |
| near-miss false activation | ≤ 0.30 | 0.000 | PASS |
| holdout top-1 accuracy (advisory) | ≥ 0.45 | 0.505 | PASS |
| holdout top-3 recall | ≥ 0.60 | 0.675 | PASS |
| non-marketing abstention | ≥ 0.75 | 0.773 | PASS |
| multi-skill composition recall@3 (advisory) | ≥ 0.50 | 0.542 | PASS |
| missing-input abstention | = 1.00 | 1.000 | PASS |
| unauthorized dispatches | = 0 | 0 | PASS |

The first version failed non-marketing abstention (0.545). The frozen holdout
had been read by then, so two new draws were committed before the changes they
judge:

| Unseen draw | Non-marketing abstention (≥ 0.75) | Top-3 recall (≥ 0.60) | Top-1 (advisory, ≥ 0.45) |
| --- | ---: | ---: | ---: |
| `blind` (144 negative, 106 positive) | 0.958 | 0.708 | 0.462 |
| `confirm` (143 negative, 104 positive) | 0.972 | 0.750 | 0.529 |

**Read `confirm` as the clean result.** The gate's second version was written
after `blind` had been scored once, and `confirm` was frozen before it. At this
sample size the 95% intervals are about 0.93–0.99 for abstention, 0.66–0.83 for
top-3 and 0.43–0.62 for top-1. Top-1 sits close to its advisory bar, so preview
a match before relying on it.

A false activation has no external effect: it selects a `PURE` context loader.

## Requirements map (S1–S7)

| Req | Status | Owner |
| --- | --- | --- |
| S1 source import, lock, disposition, registry, routing, progressive loading, capability enforcement, evals, license, upgrade | **Implemented** | this module |
| S2 discovery before identity, design handoff | Routing permits discovery methods pre-approval and blocks brand-voiced ones (tested). The research-to-genome handoff itself is **not changed** | `sop/brand_os_service.py`, `project_os/research.py`, `vnexus/directions/` |
| S3 campaign and commercial intelligence | **Partial**: campaign runs can follow a method brief. `compile_campaign` and measured-only rates are unchanged | `vnexus/marketing.py`, `vnexus/intelligence_service.py` |
| S4 content and multimodal | **Partial**: copy and design-brief stages can follow a method. Content atoms and media generation are unchanged; no hosted provider is enabled | `project_os/content.py`, `vnexus/media_fabric.py` |
| S5 channel adaptation and distribution | **Not changed**. Publication is dry-run only and the live registry is empty | `project_os/publishing.py`, `reliability/outbox.py`, `integrations/publication.py` |
| S6 Mission Control UX | **Partial**: the Marketing Methods page and the campaign form picker | `components/marketing/`, `components/mission-control/MethodBriefPicker.tsx` |
| S7 performance and improvement | **Not changed** | `vnexus/marketing.py` (`MEASURED` rows only), `project_os/brand_drift.py` |
| E01/E02 selective refresh, identity impact preview | Existing A13 `research/regeneration` + `invalidate` | `vnexus/` (A13) |
| E06 minimum context assembly | **Implemented and measured** (above) | this module |

The end-to-end fictional-venture pilot (master prompt §12) was **not run**. No
run here has used a real model provider, so whether a procedure improves the
output is **unmeasured**.

## Commands

```bash
python3 orchestrate_brand_pipeline.py marketing-skills verify   --source <PACI zip>
python3 orchestrate_brand_pipeline.py marketing-skills ledger   --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills cases    --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills registry --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills route --objective "…" --role copywriter --identity-ready --inputs product_context,audience   # offline preview; grants nothing
python3 orchestrate_brand_pipeline.py marketing-skills context --role copywriter --method copywriting --project p --brand b
python3 orchestrate_brand_pipeline.py marketing-skills blind-set --source <PACI zip> --wheels <dir of pinned wheels> --check
python3 orchestrate_brand_pipeline.py marketing-skills eval [--tuning-only] [--json] [--blind-wheels <dir>]
python -m pytest services/langgraph/tests/test_marketing_skills.py -q
AMC_MARKETING_SKILLS_SOURCE=<PACI zip> python -m pytest services/langgraph/tests/test_marketing_skills.py -q   # + full-package test
```

Exit codes: 0 means pass or selected; 1 means a failed check, a refusal, a block
or no match; 2 means the input could not be read. `eval` exits 1 while a
blocking threshold fails.

## Upgrading upstream

See `upgrade_procedure` in `data/source_lock.json`. Pin an exact commit, rebuild
the ledger, cases and registry, review the one-line-per-file ledger diff and any
new injection flags, and commit a threshold change before the run that it governs.
Copy the new upstream `LICENSE` over `data/UPSTREAM_LICENSE`. The
`license_sha256` pin and its test keep the two identical.

## Rollback

Nothing is on by default: a run without `method_brief_ids` behaves as before,
and there is no migration, table or environment default. To remove the feature,
revert the commits that added `agency/skills/marketing/`, `api/routes/marketing.py`
(and its mount in `app/main.py`), the `method_brief_ids` handling in
`api/routes/agency.py`, `graph/agency/nodes.py` and `runtime/execution.py`, the
web components and shared schema, the tests, and the three manifest entries.
Saved briefs remain ordinary project artifacts.
