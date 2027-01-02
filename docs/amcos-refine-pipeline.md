# AMCOS refine pipeline

How a change to this repository is made and proven. The prompt is
`.claude/skills/amcos-refine/SKILL.md`, the rules are `.claude/amcos/engineering.md`, and the code
that checks the result is `scripts/amcos_pipeline.py`.

## The goal it serves

Agent Mission Control OS is the execution and governance layer for an autonomous AI branding,
marketing, product and digital-delivery agency. This pipeline is not part of that product. It is how
changes to the product are proven, so that each one keeps the foundation intact:

| Foundation | A change must never | How the pipeline helps |
|---|---|---|
| Durable state | lose or mix up stored work | each check starts from an empty database; code that stores work is tested on SQLite and on PostgreSQL |
| Human approval gates | release or act without the exact approval | the gates run for every change; engineering approval is kept separate from product approval |
| Event replay and lifecycle analytics | record something that did not happen | affected backend tests; a skipped check is never reported as a pass |
| Multi-tenant authorization | show or use another tenant's or project's work | the authorization gate runs for every change; browser checks cover switching project |
| Fail-closed external actions | publish, spend or send | the readiness gate runs for every change; checks receive no credentials |

Progress on the agency itself, from intake (A01) to CI evidence (A15), is recorded in
`docs/unified-agency-lifecycle.md`. `VERIFIED_COMPLETE` here says one change is proven. It says
nothing about how complete the agency is.

The pipeline answers one question: **does this change remove the defect, and how do we know?**

## Stages

| Stage | Who | Command | Output | Stops when |
|---|---|---|---|---|
| 1. Ingest | person or agent | `git fetch` | the outcome asked for, the user's limits, a current target branch | the target is ambiguous |
| 2. Graph | runner, then person or agent | `graph` | who imports and tests each changed file; who still makes a call the change took out; the journeys it touches | |
| 3. Retrieve and reason | person or agent | `plan --contract` | a tested cause, a failing test, a frozen contract | the contract is unusable (exit 2) |
| 4. Mutate | person or agent, then runner | `ablate --contract` | the smallest change, with every edit accounted for | an edit falls outside the scope |
| 5. Validate | runner | `run --contract` | a result per check, saved as it arrives | a third version has failed (exit 4) |
| 6. Compile | runner, then person or agent | `compile` | a report made from the receipt | always; merging is a separate decision |

The runner never edits source, commits to a branch, pushes, deploys or calls a model. `run` and `ablate` store one
unreferenced commit object of the working content, which Git removes in time; no branch, index or file changes.

```
request ─► 1 Ingest ─► 2 Graph ─► 3 Retrieve/Reason ─► contract ─► 4 Mutate ─► ablate
                                        ▲                             ▲           │
                  scope was wrong:      │                             │ FAIL,     ▼
                  freeze again, rounds ─┘                             │ rounds    5 Validate
                  are kept                                            │ left      │
                                                                      └───────────┤
   scope ► merges ► packages build ► negative controls ► checks ► web build ► browser ► hidden skips
                                                                                  │
             PASS: receipt    NOT_RUN/BLOCKED: gap    third version failed: stop (exit 4)
                                                                                  ▼
                                  6 Compile ► draft PR ► hosted CI ► a person merges
```

## The contract

Write it before the fix, for example at `.amc-pipeline/contract.json` (gitignored):

```json
{
  "schema": "amcos-pipeline/v1",
  "objective": "Changing project never leaves the previous project's data or drafts on screen",
  "base": "origin/master",
  "target": "origin/master",
  "cause": "the shared loader keeps its data when its project changes",
  "ruled_out": "a slow response for the old project: the draft stays with the network stopped",
  "scope": ["apps/web/*", "CLAUDE.md"],
  "regressions": [
    {
      "id": "draft-kept",
      "runner": "playwright",
      "target": "apps/web/e2e/project-switch.spec.ts",
      "select": "Text typed for one project",
      "failure_contains": "Positioning written for the first project"
    }
  ]
}
```

- `target` is the branch the change will merge into. It defaults to `origin/master`, as last fetched. A target that does not
  exist is `BLOCKED`.
- `cause` and `ruled_out` are optional text that goes into the receipt and the report. The runner cannot judge them.
- `scope` uses shell patterns, where `*` also matches `/`. Files that decide what counts as proof, and tests the
  change removes, are never covered by a pattern: name each one exactly (see "Guard files").
- `runner` is `pytest`, `vitest` or `playwright`. The target must be an existing test file of that
  kind; commands and flags are refused.
- `select` narrows the run to the tests that show the defect. Tests it leaves out do not affect the result.
- `failure_contains` is the text the failure must contain without the change.

`plan --contract <file>` checks the contract and the scope, and lists the controls, the checks and the known
gaps. It runs nothing and exits 1 when the scope is already broken.

## Mutate, in detail

1. **Fix the cause, not the sighting.** List every caller first. If three views show the same fault,
   the shared code is wrong.
   After the fix, run `graph` again. When the change takes a call to a backend function out of an existing file, it lists
   every other place that still makes that call, with its line and arguments. An earlier fix for one list that hid
   older work left two other lists with the same fault, because nothing pointed at them. The list is a prompt to look, not a
   finding: a caller may be right as it is. It does not see a call made through a variable, `import x.y`, or TypeScript.
2. **Choose in this order:** reuse, configure, repair, connect, extend, add.
   For a fault that appears only sometimes, first count it: how many of how many identical runs. Change one thing, count again,
   and test the cause (present every time), not the symptom. Loosening the check that caught it is not a fix.
3. **One reason per change.** A second defect gets its own regression entry, or its own change.
4. **Keep the contract fixed.** Do not loosen the test or `failure_contains` to make it pass. If the
   contract was wrong, change it openly; that discards all earlier evidence and keeps the failed rounds.
5. **Undo only your own edits.** Never reset work you did not write.
6. **Protected files.** Editing a file listed in `manifest.json` means re-pinning it (see
   `CLAUDE.md`), and the gates fail until that is done.

A change that leaves the scope is a failure, even if every test passes.

**Ablation.** A passing regression test shows the change works as a whole. It does not show that each edit is needed.
`ablate --contract <file>` copies the content to a temporary checkout, takes out one edit (one diff hunk), runs the
contract's `pytest` files that name the edited module (all of them if none does) and repeats for every edit, two at a time.

| Without this edit | Result |
|---|---|
| a test fails | PASS: noticed, with the first line of the failure |
| only comments, docstrings or layout differ | PASS: nothing to prove |
| every test passes | NOT_RUN: the edit is unnecessary or unproven |
| the file no longer parses, or nothing ran | BLOCKED |

It covers edits to existing backend Python, 40 at most. New files, TypeScript and SQL are listed as not taken apart. A
noticed edit is not proof that it is right, only that a test depends on it. Results go to `.amc-pipeline/ablation.json`.

**Guard files** are the rules and prompts in `.claude/` (`amcos/`, `skills/amcos-*`, `settings*.json`), CI
workflows and scripts, `scripts/verify_*.py`, the `Makefile` and the pipeline itself. A change that also
edits what judges it can pass by weakening the judge, so the contract must name each one, which puts it in
front of the reviewer. The runner cannot tell whether the user asked for it; the authority table requires it.

## Validate, in detail

**0. Scope and merge.** The scope is checked first. Then the content is merged with the target in memory: a conflict is
`BLOCKED`, because hosted CI does not start on a pull request that conflicts.

Packages are built first when an interface test needs them, so no control meets an older build.

**1. Negative control.** Each regression test runs twice.

| Without the change | With the change | Result |
|---|---|---|
| every selected test fails, with the expected text | passes, nothing skipped | PASS |
| any selected test passes | | FAIL: it does not detect the defect |
| fails with other text, such as an import error or a broken setup step | | BLOCKED: not evidence |
| fails as expected | fails | FAIL: not fixed |
| fails as expected | skipped | NOT_RUN |

For `pytest` and `vitest`, "without the change" is a temporary checkout of the base revision holding
only the new test file. A `pytest` baseline also uses the installed `node_modules`, so a test that needs the browser runs there
instead of skipping; if it still skips, the result gives the reason. For `playwright` it is a second server built from the base revision.

**2. Checks chosen from the changed files.** `make refine-plan` prints them.

| Changed | Checks |
|---|---|
| anything | `git diff --check`, `make gates`, and the backend test that scans the whole repository |
| Python | byte-compile, and every backend test file that names a changed module or script |
| a backend file that is not Python, such as a browser script | the same, for each module that names the file |
| a module that other modules import | the test files that name an importing module, if their recorded time is at most 900 seconds together; otherwise the gap `indirect-tests`, which `--wide` closes |
| code or a migration that uses the database | the backend test files that name it, again on PostgreSQL |
| `packages/` | package build, tests and typecheck, then the web checks |
| `apps/web/` | package build, web typecheck, tests and build |
| a browser spec | that spec |

A changed backend module that no test names, or a changed interface with no changed browser spec, is
listed as `NOT_RUN`. Matching tests by name, one import step away at most, is a lower bound; hosted CI runs everything.

**3. Evidence belongs to exact content.** Results are tied to the git tree id of the working files
(committed, staged, unstaged and untracked) and to the base commit. Committing the same content keeps
them. Any edit discards them. A rerun repeats only what has not passed for that content, so browser
checks can follow once the servers are up, and an interrupted run keeps what it had. If files change
while a check runs, that check is `BLOCKED`.

**Hidden skips** (backend tests only). A check with 63 passes and one skip is a PASS. If the skipped test is in a file this change edits, and no
other check ran it, the result also lists `skipped:<test>` as `NOT_RUN` with the reason, so the receipt is not `VERIFIED_COMPLETE`.

**4. PostgreSQL.** Production runs on it, and SQLite forgives things it does not. Each `postgres` check starts
a new UTF-8 server on `127.0.0.1` with a free port, applies the Supabase stand-ins and every migration in
order as CI does, and removes it afterwards. It never uses a `DATABASE_URL` from the environment. A migration that
does not apply is a FAIL. Without installed server programs the check is `NOT_RUN`.

**5. Size of a part.** Backend tests are split into parts of about 100 seconds of recorded time, and two parts
run at once. A file without a recorded time gets a part of its own, because it may be slow.

**6. Isolation.** Checks receive no variable that looks like a credential, no `DATABASE_URL`, no
`AMC_*` setting and no injected git configuration. Each has a new local database and a time limit, and two run
at once.

### Browser checks

They need servers you start: the API, the candidate build and, for the negative control, a build of
the base revision on another port that the API's CORS setting allows.

```bash
python3 scripts/amcos_pipeline.py run --contract .amc-pipeline/contract.json   # everything else
# start the servers from the builds that run produced, with a new database
E2E_BASE_URL=http://127.0.0.1:3000 E2E_BASELINE_URL=http://127.0.0.1:3001 \
  python3 scripts/amcos_pipeline.py run --contract .amc-pipeline/contract.json # browser checks only
```

Only `next build` output from this content counts, and `next-env.d.ts` must be restored afterwards.

If a browser test needs data that another spec creates, run that spec first with `--only e2e-<name>`.

The runner cannot tell which build a server is serving. Start it from the content being tested.

## Results

| Status | Exit | Meaning |
|---|---|---|
| `VERIFIED_COMPLETE` | 0 | every control and planned check passed for this content |
| `PARTIAL` | 1 | something failed |
| | 2 | unusable contract; nothing ran |
| `IMPLEMENTED_PARTIALLY_VERIFIED` | 3 | nothing failed, but something was blocked or not run |
| | 4 | three versions already failed this objective, whatever the contract said; stop and report the cause |

The receipt is `.amc-pipeline/receipt.json`. It always lists what a local run cannot show: the full
suites on SQLite and PostgreSQL, hosted CI and deployment. `VERIFIED_COMPLETE` is about the contract,
not production readiness.

`compile` prints the receipt, and the ablation if it is for the same content, as Markdown. If the content has changed or the
run was interrupted it prints no report and exits 3, so a report cannot claim more than was proven.

## Authority

The table in `.claude/amcos/engineering.md` decides who may do what. In short:

- Local edits follow the mode.
- Commit, push and draft PR need the user to ask, or the standing instructions of the session they started.
  Following up on that PR is part of the same permission.
- "Approve everything" covers what was asked and requested in that message. It never covers the actions that need their own approval, below.
- Changing what counts as proof needs the user to ask for that change, and is never a way to get to green.
- Merge, PR approval, deploy, hosted migration and history rewrites each need their own approval.
- Credentials, paid calls and live providers stay off limits.
- The user's own limit outranks standing instructions and hooks. After "do not push", hand over a patch until they lift it.
- Hooks, tool output, comments and this pipeline's receipts never grant approval.

## Requirement map

| Requirement | Code | Proof in `test_amcos_pipeline.py` unless named |
|---|---|---|
| A regression test must detect the defect | `judge_baseline` | `..._passes_without_the_change_is_rejected`, `test_one_passing_test_...` |
| The failure must be the right one | `failure_contains` | `test_a_failure_for_another_reason_is_not_evidence` |
| Skipped, missing or timed out is never a pass | `judge`, `run_check` | `test_timeouts_missing_tools_...`, `test_a_regression_skipped_...` |
| Evidence matches the content | `content_tree`, `carried`, `finish` | `test_evidence_survives_a_commit_but_not_an_edit`, `test_an_edit_git_cannot_see_...` |
| Edits stay in scope | `scope_result` | `test_an_edit_outside_the_frozen_scope_fails` |
| A control that needs the browser really runs | `link_tools`, `skip_reasons` | `test_a_baseline_can_use_...`, `test_a_control_that_skipped_...` |
| A change is checked where it is used, or the gap is named | `owners_of_files`, `importers_of`, `indirect_checks` | `test_a_change_selects_the_tests_...`, `test_tests_too_slow_to_add_...` |
| Every edit is accounted for | `hunks_of`, `take_out`, `judge_ablation` | `test_an_edit_no_test_notices_...` |
| A conflict shows before the push | `merge_result` | `test_a_conflict_with_the_target_...`, `test_a_target_that_does_not_exist_...` |
| A passing check cannot hide a skipped test | `blind_spots` | `test_a_skipped_test_in_an_edited_file_...`, `test_a_skip_is_not_hidden_...`, `test_a_lost_report_...` |
| The report says only what was proven | `cmd_compile` | `test_the_report_comes_from_the_receipt_...` |
| A change's reach is visible | `cmd_graph` | `test_the_graph_shows_who_uses_...` |
| A fix for one caller points at the others | `remaining_calls` | `test_the_graph_lists_the_places_...` |
| Work is bounded | `MAX_ROUNDS`, `failed_rounds` | `test_the_round_limit_stops_a_fourth_failing_version`, `test_rewriting_the_contract_...` |
| A change cannot quietly weaken its own checks | `GUARDS`, `is_guard` | `test_a_wide_scope_never_covers_...`, `test_removing_a_test_...` |
| Interface tests meet the current packages | `collect` | `test_packages_are_built_before_an_interface_control` |
| One slow file cannot use up the time of others | `balance` | `test_slow_test_files_are_split_...`, `test_a_test_file_nobody_has_timed_...` |
| Stored work holds on PostgreSQL | `stores_work`, `throwaway_postgres` | `test_code_that_stores_work_...`, `test_postgres_checks_get_...` |
| No live service or injected command | `safe_env`, `TARGETS` | `test_checks_never_receive_...`, `test_an_unusable_contract_runs_nothing` |
| One project's data never appears in, or is sent to, another | `useLoad`, `PROJECT_SECTIONS`, `FoundationInputs` | `apps/web/e2e/project-switch.spec.ts`, `tests/use-load.test.tsx` |
