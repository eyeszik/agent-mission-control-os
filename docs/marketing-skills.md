# Marketing methods (pinned upstream `marketingskills`)

`services/langgraph/agency/skills/marketing/` imports the 53 marketing methods of
[`coreyhaines31/marketingskills`](https://github.com/coreyhaines31/marketingskills)
(release 2.14.64, commit `90606af73c0848bc7d86e011a2e305c83961e0b3`, MIT,
Copyright (c) 2025 Corey Haines) as **governed procedure**: pinned, hash-verified,
routed deterministically, loaded only when selected, and dispatched only through
the existing N3 capability gate. It adds no workflow engine, approval store,
artifact store, scheduler or provider. Method text never grants authority.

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
* `IDENTITY`: brand-voiced methods need `identity_ready is True`. Unknown is not approved.
* `INPUT`: an explicitly absent required input excludes the method. Unstated inputs leave it eligible as `INPUTS_UNVERIFIED`, never `READY`.

It then ranks what survives with BM25 over each method's own scope (upstream
"For X, see Y" handoffs are removed and kept as exclusions), name, headings,
reference names and upstream example prompts. There is no model call, and
identical requests route identically. A handoff is never a prerequisite, so
every entry's `dependencies` is empty: upstream declares none, and no dependency
filter is applied. If the best match is filtered out, the
router reports why (`NO_ELIGIBLE_METHOD`, `MISSING_INPUT`,
`IDENTITY_NOT_APPROVED`) instead of substituting a weaker method. It abstains
(`NO_MATCH`) below a score of 8.0 or with fewer than 2 distinctive shared terms.

Research and strategy methods do not require identity, so discovery
(`customer-research`, `competitor-profiling`, `product-marketing`, …) runs
before identity approval. Copy, creative, email, SMS, PR and sales methods
(13 in total) do require it.

## Dispatch and context

`dispatch_marketing_method(role_id, method_id, payload)` calls
`dispatch_skill(..., registry=MARKETING_SKILL_REGISTRY)`. This is the
dispatcher's own capability check against a marketing-only table, so the 53
method skills are not in the global `SKILL_REGISTRY` and do not change the ACE
v12 action catalog. Every method skill is `PURE` with no provider. The handler
requires a non-empty `tenant_id` and `project_id` and refuses brand-voiced
methods without an approved identity. It returns progressively assembled
context: registry metadata, then the selected `SKILL.md`, then explicitly
requested references owned by that method, then caller-supplied approved
context (recorded by hash, as data), then the output contract (the N1 artifact
type its N3 role produces).

**Caller obligation.** `identity_ready` must come from
`vnexus.production.approved_projection` on the server, never from a client.
This module has no HTTP route, so no client can supply it today.

Context use for `copywriting` alone is 18,615 bytes. With its
`references/copy-frameworks.md` it is 33,014 bytes. Loading all 53 methods
would take 884,316 bytes, and the full collection 8,295,642.

## Measured routing evaluation (G03)

Thresholds were frozen before implementation. The run tuned on `prompts.json`
only, and the holdouts were read once, for this report.

| Threshold | Rule | Observed | Status |
| --- | --- | ---: | --- |
| dev top-1 accuracy | ≥ 0.70 | 0.764 | PASS |
| dev top-3 recall | ≥ 0.85 | 0.859 | PASS |
| near-miss false activation | ≤ 0.30 | 0.000 | PASS |
| holdout top-1 accuracy (advisory) | ≥ 0.45 | 0.514 | PASS |
| holdout top-3 recall | ≥ 0.60 | 0.691 | PASS |
| **non-marketing abstention** | **≥ 0.75** | **0.545** | **FAIL** |
| multi-skill composition recall@3 (advisory) | ≥ 0.50 | 0.542 | PASS |
| missing-input abstention | = 1.00 | 1.000 | PASS |
| unauthorized dispatches (634 attempts) | = 0 | 0 | PASS |

The abstention threshold was fitted on 12 short tuning prompts and did not
transfer to the 32 longer, judgement-style holdout prompts. It was **not**
re-tuned against holdouts. `test_routing_abstains_on_non_marketing_prompts` is a
strict `xfail`: it stays visible, and it breaks if the metric silently changes.
To fix it, write a new unread holdout set (upstream's own guidance), then try a
domain gate on the tuning set, and only then judge on the new set.

A false activation has no external effect: it selects a `PURE` context loader.

## Requirements map (S1–S7)

| Req | Status in this change | Owner |
| --- | --- | --- |
| S1 source import, lock, disposition, registry, routing, progressive loading, capability enforcement, evals, license, upgrade | **Implemented**. G03 has one blocking FAIL (above) | this module |
| S2 discovery before identity, design handoff | Routing permits discovery methods pre-approval and blocks brand-voiced ones (tested). The research-to-genome handoff itself is **not changed here** | `sop/brand_os_service.py`, `project_os/research.py`, `vnexus/directions/` |
| S3 campaign and commercial intelligence | **Not changed**. Existing `compile_campaign` and measured-only rates | `vnexus/marketing.py`, `vnexus/intelligence_service.py` |
| S4 content and multimodal | **Not changed**. Existing `ContentAtom`, `FORMAT_RULES`, `derive_variant(s)`, `assert_lineage`, `exhaustion_map`. No hosted generation provider is enabled | `project_os/content.py`, `vnexus/media_fabric.py` |
| S5 channel adaptation and distribution | **Not changed**. Publication is dry-run only and the live registry is empty | `project_os/publishing.py`, `reliability/outbox.py`, `integrations/publication.py` |
| S6 Mission Control UX | **Not changed**. No UI in this slice | `components/mission-control/vnexus/`, `ContentCalendarPanel.tsx` |
| S7 performance and improvement | **Not changed** | `vnexus/marketing.py` (`MEASURED` rows only), `project_os/brand_drift.py` |
| E01/E02 selective refresh, identity impact preview | Existing A13 `research/regeneration` + `invalidate` | `vnexus/` (A13) |
| E06 minimum context assembly | **Implemented and measured** (above) | this module |

The end-to-end fictional-venture pilot (master prompt §12) was **not run** in
this change. Its delivery steps depend on S4–S6 surfaces that this slice does
not touch.

## Commands

```bash
python3 orchestrate_brand_pipeline.py marketing-skills verify   --source <PACI zip>
python3 orchestrate_brand_pipeline.py marketing-skills ledger   --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills cases    --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills registry --source <PACI zip> --check
python3 orchestrate_brand_pipeline.py marketing-skills route --objective "…" --role copywriter --identity-ready --inputs product_context,audience
python3 orchestrate_brand_pipeline.py marketing-skills context --role copywriter --method copywriting --tenant t --project p --identity-ready
python3 orchestrate_brand_pipeline.py marketing-skills eval [--tuning-only] [--json]
python -m pytest services/langgraph/tests/test_marketing_skills.py -q
AMC_MARKETING_SKILLS_SOURCE=<PACI zip> python -m pytest services/langgraph/tests/test_marketing_skills.py -q   # + full-package test
```

Exit codes: 0 means pass or selected; 1 means a failed check, a refusal, a block
or no match; 2 means the input could not be read. `eval` exits 1 while a
blocking threshold fails, so today it exits 1.

## Upgrading upstream

See `upgrade_procedure` in `data/source_lock.json`. Pin an exact commit, rebuild
the ledger, cases and registry, review the one-line-per-file ledger diff and any
new injection flags, and commit a threshold change before the run that it governs.
Copy the new upstream `LICENSE` over `data/UPSTREAM_LICENSE`. The
`license_sha256` pin and its test keep the two identical.

## Rollback

The change is additive. Delete `agency/skills/marketing/`, the `marketing-skills`
CLI entry, `tests/test_marketing_skills.py`, this page and its pointer in
`agency/skills/CLAUDE.md`; revert the optional
`registry=` argument in `dispatcher.py` and the `agency/skills/marketing/data/*`
build include in `pyproject.toml`; and remove the three manifest entries.
No migration, table, route or environment default was added.
