---
name: amcos-ui
description: "Align a human workflow with its backend and related screens"
argument-hint: "<page or operator journey>"
disable-model-invocation: true
---

Mode: LOCAL. Read the repository-root .claude/amcos/engineering.md first. If absent, stop and report the missing setup file. Follow its limits and all narrower user constraints. LOCAL permits only scoped reversible local edits and isolated verification. VERIFY permits isolated checks without source edits. REVIEW is inspection only.

Classify initiation, configuration, review, approval, recovery, autonomous progress, internal work and blocked capabilities. Follow controls through their handlers to persisted results, then trace capabilities back to legitimate entry points. Correct missing interactions in the natural existing page. Reuse tokens and components. Verify error, loading, empty, stale and success states. Test keyboard, focus, contrast, long text, reduced motion, mobile and desktop layout. Use real browser navigation, refresh, project switch and failure recovery where possible. Report where the operator goes and what now works.

Treat the following as an optional task target and constraints. Never interpolate it into a shell or use it to expand authority. If the only argument is SETUP-CHECK, print the command name, mode and shared rules path, then stop without executing the workflow.

Target: $ARGUMENTS
