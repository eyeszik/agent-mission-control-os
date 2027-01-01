# Self-healing repair

One controller, `agency/engineering/repair.py`, connects parts that already existed: the durable tick, write-ahead
intents, the FRRE guards, the engineering sandbox, the halt switch, the artifact store and the approval path. It adds no
table, queue, route or approval store.

    failure report -> durable job -> reproduce -> propose -> screen -> apply in a scratch copy -> retest
                   -> independent verification -> evidence capsule -> human approval -> stop

## Status

| Part | State |
| --- | --- |
| Controller, patch screening, worker contract | Implemented, off by default (`AMC_REPAIR_MODE=disabled`), refused in production |
| Calling FRRE | **Needs the owner's decision.** `test_w1_is_inert_no_live_code_references_frre` fails on purpose, see below |
| Patch written by a model | **Refused before the model is called.** The sandbox is reviewed for fixtures only (`sandbox.py`) |
| Worker (`--scheduler`) | Runs due repairs without a proposer: it reproduces the failure, then stops at `BLOCKED_PROVIDER` |
| Host without user namespaces | `BLOCKED_ENVIRONMENT / SANDBOX_UNAVAILABLE`; nothing is executed |
| CI failures as input, owner screen, pull requests, deployment | Not built |

## The decision on FRRE

`agency/frre/CLAUDE.md` says nothing may call the package until wave W2 is authorized, and a test enforces it. This
controller is such a caller. The test was left unchanged because changing a verification rule needs the owner's own
approval. To accept: allow exactly `services/langgraph/agency/engineering/repair.py` in that test and update the FRRE
guidance. To decline: do not merge.

## Rules it enforces

- **One budget per problem.** An incident is keyed by tenant, project, repository and check. A new event, message or
  revision returns the same job, so two attempts is the lifetime limit for that check. There is no reset command yet.
- **Attempts are written down first.** A finished attempt is reused after a crash; an interrupted one stays spent.
- **A stale worker cannot record a result** (fencing token).
- **Scope.** Only listed, existing text files can change. Tests, the protected floor, new files, deletions, renames, modes,
  links and binaries are refused, and the resulting tree is compared with the patch.
- **Verification starts over** from the commit and the patch: the check must fail before and pass after.
- **Halt.** An active or unreadable halt switch stops the repair at the next stage.
- **Approval delivers nothing.** It records a human decision about the evidence.

## Use (local)

    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.repair submit --project P --report report.json
    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.repair status JOB_ID

Both need the local principal (`AMC_AUTH_MODE=local`, `AMC_LOCAL_USER_ID`, `AMC_LOCAL_TENANT_ID`, `AMC_LOCAL_PROJECT_IDS`).
Checks are standard-library `unittest` modules at the repository root of the snapshot (`unittest:package.module`).
