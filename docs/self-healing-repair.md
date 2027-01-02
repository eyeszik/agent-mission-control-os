# Self-healing repair

One controller, `agency/engineering/repair.py`, connects parts that already existed: the durable tick, write-ahead
intents, the FRRE guards, the engineering sandbox, the halt switch, the artifact store and the approval path. It adds no
table, queue or approval store. Its only routes read.

    failure report -> durable job -> reproduce -> propose -> screen -> apply in a scratch copy -> retest
                   -> independent verification -> evidence capsule -> human approval -> stop

## Status

| Part | State |
| --- | --- |
| Controller, patch screening, worker contract | Implemented, off by default (`AMC_REPAIR_MODE=disabled`), refused in production |
| Calling FRRE | Approved for this controller only |
| Patch written by a model | **Refused before the model is called.** The sandbox is reviewed for fixtures only (`sandbox.py`) |
| Worker (`--scheduler`) | Runs due repairs without a proposer: it reproduces the failure, then stops at `BLOCKED_PROVIDER` |
| Host where the sandbox cannot prove isolation | `BLOCKED_ENVIRONMENT / SANDBOX_UNAVAILABLE`; nothing is executed. See "Where the sandbox starts" |
| Owner screen: the Repair Center (`/repairs`, and a section of `/agency`) | Implemented. It reads and decides; it never runs or applies a repair |
| CI failures in the Repair Center (`ci_intake.py`) | Implemented, started by hand. It reads and records; it never repairs |
| Repairing a pytest or Playwright check, applying an approved repair, pull requests, deployment | Not built |

## FRRE

The owner approved this controller as the only caller of `agency/frre/` on 2027-01-01. A test requires exactly this caller.

## Rules it enforces

- **One budget per problem.** An incident is keyed by tenant, project, repository and check. A new event, message or
  revision returns the same job, so two attempts is the lifetime limit for that check. There is no reset command yet.
- **Attempts are written down first.** A finished attempt is reused after a crash; an interrupted one stays spent.
- **A stale worker cannot record a result** (fencing token).
- **Scope.** Only listed, existing text files can change. Tests, the protected floor, new files, deletions, renames, modes,
  links and binaries are refused, and the resulting tree is compared with the patch.
- **Verification starts over** from the commit and the patch: the check must fail before and pass after.
- **The project must exist**, in the caller's tenant, before a failure is accepted.
- **One broken repair stays alone.** Its fault is logged and reported as `ERROR`; the worker and other repairs continue, and
  the job is picked up again when its lease ends, without repeating a finished attempt.
- **Halt.** An active or unreadable halt switch stops the repair at the next stage.
- **Approval delivers nothing.** It records a human decision about the evidence, and `status` shows that decision.

## Repair Center

`GET /projects/{id}/repairs` lists a project's repairs, those waiting for a decision first (at most 100, with the full count).
`GET /projects/{id}/repairs/{job_id}` returns one in full (`agency/engineering/repair_view.py`), by its
own id or its evidence file's id, so a link from an approval works even when the list has no room for that repair. A decision is the existing
`POST /approvals/{id}/decide`; there is no second decision route.

- **The evidence shown is the evidence approved.** The stored file is read back by its content hash, and that hash, the
  artifact and its version must equal the ones in the approval. Otherwise nothing from it is shown and the screen offers only
  rejection. The same applies when part of the change is hidden or too long to show. These are limits of the screen: the
  server binds an approval to the hash, and does not know what a person was able to read.
- **Success is read, not assumed.** After sending, the screen reads the repair again and reports what is stored: confirmed,
  decided by someone else, replaced, refused or not confirmed. A repeat uses the same idempotency key.
- **Text that looks like a secret or personal data is hidden and marked** in messages, causes, output, patches, codes and
  reasons. File paths and check names are shown as they are: both must already exist in the repository.
- **Other screens only link here.** The Approvals section and Mission Control list a waiting repair but cannot decide it.
- **Not recorded, so not shown:** severity, which record supports which statement, and how the other checks did before the change.

## CI failures

    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.ci_intake --project P             # once
    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.ci_intake --project P --every 300  # keep watching

It reads the newest finished run of `ci.yml` on `--branch` (default `master`) through the signed-in `gh` command, GET only. CI is
not changed and holds no AMCOS credential. It needs the local principal below.

- **One item per failing test file and branch.** While CI stays red, the item is updated to what the newest failing run says.
- **Nothing that failed is left out.** A job that names no test is listed with the step that failed, in one item per branch. Above
  20 files the rest are counted. GitHub keeps 10 errors per step, and the item says so when that limit was reached.
- **Only a whole run that passed closes an item.** A cancelled, older or other branch's run closes nothing. A later failure is a new item.
- **Only this repository's own runs count.** A fork's pull request can use the same branch name, so its runs are ignored.
- **No repair is tried.** CI runs pytest and Playwright; the sandbox runs standard-library `unittest` only. The item says
  `CHECK_NEEDS_A_PERSON`, and nothing is executed, sent to a model or put up for approval.
- **Every backend job that writes a test report names its failing tests**, including a file that could not be imported ("whole
  file"). `test_ci_annotation_scripts.py` fails if a job writes a report and does not publish it.

## Use (local)

    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.repair submit --project P --report report.json
    AMC_REPAIR_MODE=local python -m services.langgraph.agency.engineering.repair status JOB_ID

Both need the local principal (`AMC_AUTH_MODE=local`, `AMC_LOCAL_USER_ID`, `AMC_LOCAL_TENANT_ID`, `AMC_LOCAL_PROJECT_IDS`).
Checks are standard-library `unittest` modules at the repository root of the snapshot (`unittest:package.module`).

## Where the sandbox starts

It needs unprivileged user namespaces, and it refuses in two cases that are easy to miss:

- **`/usr/bin/python3` is a link through `/etc/alternatives`.** The sandbox has no such directory, so the interpreter is not
  found. It must be a file, or a link that stays inside `/usr`.
- **The worker runs as root.** The kernel does not apply the process limit to root, so the limit cannot be proven.

On such a host the controller tests use a non-isolated stand-in on fixed fixture code, and the real-sandbox test skips.
