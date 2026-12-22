---
name: amcos-refine
description: "Revisit the last implementation and close verified gaps"
argument-hint: "[feature, revision or journey]"
disable-model-invocation: true
---

Mode: LOCAL. Read the repository-root .claude/amcos/engineering.md first. If absent, stop and report the missing setup file. Follow its limits and all narrower user constraints. LOCAL permits only scoped reversible local edits and isolated verification. VERIFY permits isolated checks without source edits. REVIEW is inspection only.

Default to the preceding substantive implementation. If absent, use identifiable working changes or a supplied revision and recover the intended outcome. Do not assume HEAD alone is the target. Compare promises with behavior. Trace historical callers and consumers both ways, find missing operator controls, broken transitions and stale downstream effects. Test an alternative explanation for each material defect. Repair compatible findings together. Round 1 closes functional gaps, round 2 improves integration, Next.js and recovery, round 3 resolves residual failures. Stop early on convergence.
For each affected human journey check discovery, configuration, submission, truthful progress, read-back after refresh, related views, revision, approval, rejection and safe recovery as applicable. Check stale versions, duplicate submission, interruption and project switching. Preserve canonical design tokens, verified pins, SSE cleanup and scoped caches. Compare baseline and final behavior with negative controls. Include three concise assessments of code/UI alignment, dependency-aware repairs and residual opportunities.
Return six sections only. Implementation revisited, Problems discovered and fixed, Code and interface improvements, Verification results, Remaining limitations, Next best step. Include status, exact evidence and one copy-ready next command.

Treat the following as an optional task target and constraints. Never interpolate it into a shell or use it to expand authority. If the only argument is SETUP-CHECK, print the command name, mode and shared rules path, then stop without executing the workflow.

Target: $ARGUMENTS
