---
name: amcos-implement
description: "Implement a specified AMCOS capability end to end"
argument-hint: "<feature and acceptance outcome>"
disable-model-invocation: true
---

Mode: LOCAL. Read the repository-root .claude/amcos/engineering.md first. If absent, stop and report the missing setup file. Follow its limits and all narrower user constraints. LOCAL permits only scoped reversible local edits and isolated verification. VERIFY permits isolated checks without source edits. REVIEW is inspection only.

Require a concrete objective. Define the operator, trigger, expected persisted result and one failure condition. Inspect existing native paths and implement a complete vertical slice with appropriate UI, domain logic, data contract, tests and docs. Preserve planning-only systems and existing release gates. Verify the operator can reach the result and recover from failure. Do one final refinement pass within this budget. Explain how to use the feature.

Treat the following as an optional task target and constraints. Never interpolate it into a shell or use it to expand authority. If the only argument is SETUP-CHECK, print the command name, mode and shared rules path, then stop without executing the workflow.

Target: $ARGUMENTS
