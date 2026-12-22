---
name: amcos-verify
description: "Independently verify a feature or current change without source edits"
argument-hint: "[feature, revision or current changes]"
disable-model-invocation: true
---

Mode: VERIFY. Read the repository-root .claude/amcos/engineering.md first. If absent, stop and report the missing setup file. Follow its limits and all narrower user constraints. LOCAL permits only scoped reversible local edits and isolated verification. VERIFY permits isolated checks without source edits. REVIEW is inspection only.

Freeze expected outcomes from original instructions and verified contracts. Identify current candidate and test environment. Independently exercise relevant success, denial, boundary, persistence, replay, recovery, integration, browser and regression scenarios. Check real read-back and one disconfirming example per material claim. Classify PASS, FAIL, BLOCKED, NOT_RUN or justified NOT_APPLICABLE. Report commands, observations and gaps. Do not repair. Keep tracked files unchanged.

Treat the following as an optional task target and constraints. Never interpolate it into a shell or use it to expand authority. If the only argument is SETUP-CHECK, print the command name, mode and shared rules path, then stop without executing the workflow.

Target: $ARGUMENTS
