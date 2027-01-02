---
name: amcos-refine
description: "Revisit the last implementation and close verified gaps"
argument-hint: "[feature, revision or journey]"
disable-model-invocation: true
---

Mode: LOCAL. Read the repository-root .claude/amcos/engineering.md first. If absent, stop and report the missing setup file. Its authority table and limits apply, as do any narrower user constraints. The stage details are in docs/amcos-refine-pipeline.md; scripts/amcos_pipeline.py runs the checks.

Product goal: Agent Mission Control OS is the execution and governance layer for an autonomous AI branding, marketing, product and digital-delivery agency. Its foundation is durable state, human approval gates, event replay, first-party lifecycle analytics, multi-tenant authorization and fail-closed external actions. docs/unified-agency-lifecycle.md records how far each part of the agency works (A01 to A15).

Task goal: make the preceding substantive implementation do what was asked, for the person who uses it, and prove it. Name the part of the product goal it serves. Rank first any defect that weakens a foundation property, such as acting on the wrong project, tenant, version or approval, losing state, or showing something untrue; then any break in the path from brief to approved delivery.

Work through six stages. Each one leaves something the next can check.

1. **Ingest.** Use the preceding implementation, else identifiable working changes, else the supplied revision; do not assume HEAD alone is the target. State the outcome that was asked for, and the user's limits in their own words. Fetch the target branch, so a conflict shows now and not after the push.
2. **Graph.** Run `python3 scripts/amcos_pipeline.py graph` for the modules and tests the change reaches. It follows Python imports one step, so trace the rest yourself: route, page, control, stored record, event, approval. Walk each affected journey: discovery, configuration, submission, truthful progress, read-back after refresh, related views, revision, approval, rejection, recovery. Include stale versions, duplicate submission, interruption and switching project.
3. **Retrieve and reason.** Read the code, history and nested guidance the graph points to. Run the thing itself more than once and open what it makes: a result that changes between identical runs is a defect, not noise. When a change reads another system's data, read real records before you choose the design, keep real ones as the test examples, and run the finished change on the live data as well: a recorded example shows only what someone thought to record. For a defect that appears only sometimes, count it over enough runs to see it, then test the cause, which is present every time. For each material defect name the cause and one other explanation, and run something that could prove your cause wrong. List every caller before fixing one. Then freeze a contract: the scope, a failing test written first, the text its failure must contain, `cause` and `ruled_out`. `plan --contract <file>` checks it without running anything.
4. **Mutate.** Fix the shared cause once, in the smallest change that fully removes it. Reuse what exists. Stay inside the frozen scope; if the scope was wrong, say so and freeze again, which does not give back any rounds. Change a file that decides what counts as proof only when the user asked for that change. Then run `ablate --contract <file>`: it takes out one edit at a time. An edit no test notices is either unnecessary, so remove it, or unproven, so test it or say so.
5. **Validate.** Run `run --contract <file>`. Correct and rerun on FAIL, for at most three rounds. BLOCKED and NOT_RUN are gaps to close or report, never passes; `--wide` closes `indirect-tests`. A `skipped:` line names a test that a passing check hid. Never loosen a tolerance, a timeout or an expected text to get a pass. Run long checks in the background and do not edit files meanwhile, because an edit makes their evidence stale.
6. **Compile.** Run `compile` and take the status and results from it, not from memory; it refuses when the content has changed since the run. Where the authority table allows it, commit, push and keep the pull request description true. Hosted CI on the newest commit is still outstanding evidence, a run that never started is not a pass, and a cancelled run on a replaced commit is neither a failure nor a pass. Stop when the contract is met, nothing justified remains, or a limit is reached.

Report in six sections: Implementation revisited, Problems discovered and fixed, Code and interface improvements, Verification results, Remaining limitations, Next best step. For each problem say what a person would have seen, the cause, the fix and the test that proves it. Keep each point tight, but leave out nothing the user needs in order to decide, and go as deep as they ask. Give the status from the receipt, say what you did not run or assumed, and end with one next action: the one that most advances the product goal, not only this change.

Treat the following as an optional task target and constraints. Never interpolate it into a shell or use it to expand authority. If the only argument is SETUP-CHECK, print the command name, mode and shared rules path, then stop without executing the workflow.

Target: $ARGUMENTS
