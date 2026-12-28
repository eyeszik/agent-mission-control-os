# agency/intake

_Guidance for this directory, moved verbatim from the root `CLAUDE.md` so it loads only when working here. Cross-cutting rules stay in the root file._

## Governed intake mission — words to a release decision

`services/langgraph/agency/intake/` connects a raw request to a release verdict through existing primitives only:

- **Intent.** A deterministic `compile_intent`, with no model call. Facts keep source spans. Publish, spend and send are `FORBIDDEN_TO_INFER`. Approval wording is only an `APPROVAL_CANDIDATE`. `SIMULATION` is a server argument, never inferred from text.
- **Project.** `resolve_project` filters on tenant, then `Principal` access, then archived state, before matching. Filtered projects are counted, never named. The order is explicit id, then name/slug/brand, then the active project. Ties, or a named project that differs from the active one, are `AMBIGUOUS`.
- **Context.** `compile_context` wraps the unchanged `project_os.memory.resolve`. On top of it, it:
  - takes conversation memory (M3) only from this thread;
  - drops learning memory (M6);
  - applies an authority floor;
  - withholds same-authority conflicts;
  - reports all-stale subjects as `UNRESOLVED_STALE`;
  - enforces a byte budget.

  The capsule hash covers the selected memory and the mission's input artifact heads. The mission's own output type is excluded, so replays keep their identity.
- **Execution.** It runs through the existing compiled planner and `execute_mission` in LOCAL mode.
- **Verification.** `verify_artifact` re-reads the stored bytes and checks the SHA-256 against the recorded hash, the version binding, SVG structure, `svg_safety` and palette conformance. A type with no verifier is `INCONCLUSIVE`, never `PASSED`.
- **Approval.** It uses the existing `approvals` table and a run with `needs_approval` and `initiated_by`, so `/approvals/{id}/decide` enforces the approver role and separation of duties. The subject hash is the verified content hash.
- **Release.** `release_gate` fails closed on simulation, a stale verification, or an approval that is missing, pending, rejected, stale, mismatched or self-approved. It never performs an effect.
- **Research.** A bound, real mission opens its deliverable family's fixed research questions on the project through `project_research.define_question` (no evidence, stable ids, none in simulation). A question already on the project is left untouched, so a replay never resets a person's disposition or edits. Intake never answers or sources them.
- **External effects.** Publish, spend and send are never dispatched. Each gets a `NonActionReceipt` that states its own limits.

- **Handoff families.** Websites, campaigns, brand strategy, automations and research have their own owners. `handoff.py` recognises them (what is asked for wins over what is only mentioned; "automate" and "research" are verbs, so what follows is their object) and `run_mission` refuses them. `agency_os/briefs.py` saves the brief as one `knowledge_capsule` artifact and opens its research. It never starts a framework plan, decides applicability, opens an approval or visits the stated web address; a person does those on the owner's screen. Don't add a producer here for something another subsystem owns. `agency_os/brief_work.py` records which stored file answers a brief, only when a person says so and only for exact versions; a link is never an approval.

This directory adds no route, table, event type or migration; HTTP access is through `/agency-os`. Details: `docs/intake-mission.md`.
