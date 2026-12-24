# Production launch plan

**Status:** 2026-12-23. The repository fixes B1 to B6 are written and wait for merge. Nothing live has been touched.
Each step marked **Approval** needs its own yes from the owner. The gates in `production-activation.md` still decide when production is `ACTIVE`.

**Goal of the first launch:** two real people sign in, run a campaign brief on a real model, one approves the
other's work, and the approved package can be downloaded. Publishing, email and ad spend stay off.

## 1. Where things stand

| Area | Finding | Basis |
|---|---|---|
| Vercel | One team on the Hobby plan, no projects | Read from the account today |
| Supabase | Free plan, two active projects. The one that holds `amc` reports healthy, but every database read timed out | Read from the account today, three attempts |
| Database contents | Two of 24 migrations applied, 11 empty tables | README, checked 2026-12-08. Not confirmed today |
| Database upgrade | Starting from those two migrations, the other 22 applied cleanly and gave 92 tables, all with row-level security | Rehearsed today on a disposable PostgreSQL 16; Supabase runs 17 |
| Configuration gates | Every check in `deploy_dry_run.py` passes, including `/ready` on PostgreSQL | Run today |
| Accounts | No users, tenant or project | README, 2026-12-08 |

## 2. Problems found, and their fixes

B1 to B6 are fixed in the pull request that adds this plan. B7 is a decision about people and is still open.

| # | Problem | Why it mattered | Fix |
|---|---|---|---|
| B1 | The API cannot start on Vercel as the runbook describes. With `services/langgraph` as the root, `import app.main` fails: `No module named 'services'` (tested) | The runbook's backend step would fail | The API runs as a container; Vercel keeps only the web app. The unusable API manifest is removed, and a gate stops it returning |
| B2 | Runs execute inside the request, with up to 45 s per model call, against a 60 s Vercel function limit. Files need a durable disk, and the worker must share it | Long runs would be cut off and files lost | One container runs API and worker on one volume. If either stops, the container stops so the host restarts it |
| B3 | No container image exists, and `infra/run/amc-api.sh` listens only on `127.0.0.1` | Nothing to deploy, and it could not be reached | `Dockerfile`, `infra/run/amc-container.sh`, and `AMC_API_HOST`, which refuses other hosts unless Supabase sign-in is on |
| B4 | `/ready` returns 200 on a database with no tables (tested) | The main launch gate can pass on a broken database | `/ready` returns 503 and names the first missing migration |
| B5 | The migration playbook proves which database is production from a live API or live data. Before a first launch neither exists | The first migration can never satisfy it | `scripts/first_launch.py`, a read-only check that works only while every table is empty (playbook §0e) |
| B6 | No script creates the first tenant, project and memberships | Sign-in would work but show nothing | `supabase/bootstrap/first_tenant.sql` creates the tenant, an owner and a reviewer. The owner creates the first project in the app |
| B7 | In production nobody can approve their own run, and the bypass is refused | **One person alone cannot deliver anything** | Have a second person with a `reviewer` role from day one |

## 3. Recommended setup

```
Browser ── web app (Vercel) ── API + worker (one host, one volume) ── PostgreSQL + sign-in (Supabase)
                                        └── model provider
```

- **Web app: Vercel.** Already configured in the repository. Hobby is for non-commercial use, so an agency needs Pro.
- **API and worker: one Fly.io machine with a volume.** Its machines are small virtual machines, so the page-build
  sandbox, which needs Linux user namespaces, should work there. This must be tested before launch. Many container
  hosts block that feature, and disks there often attach to only one service.
- **Database and sign-in: the existing Supabase project**, on the Pro plan for daily backups and no pausing. If it
  still cannot be read, or holds unrelated data, use a new project instead.

### Monthly cost (estimate, US dollars)

| Item | Cost | Note |
|---|---|---|
| Vercel Pro | 20 | One paid seat |
| Supabase Pro | 35 | 25 for the plan, 20 for two projects' compute, less a 10 credit. About 45 with a third project |
| Fly.io machine and 20 GB volume | 16 to 28 | 2 GB or 4 GB of memory; rendering pages may need 4 GB |
| **Fixed total** | **about 71 to 83** | |
| Model provider | by use | Capped at 60,000 tokens a run and 60 runs an hour per tenant by default |

Prices come from search results on 2026-12-23, some from third parties. Confirm them at checkout. Running the web app on
the same machine as the API would save the 20 for Vercel, at the price of one more thing to operate.

## 4. Steps

### Phase A: make the repository launchable (no live systems)
1. Written: B1 to B6 with tests, and `production-activation.md` corrected to match.
2. CI builds the image, starts it against PostgreSQL 17 and runs the smoke checks, including one sandboxed page build.
3. **Approval:** merge.

**Done when:** CI starts the real image, `/ready` refuses an empty database, and a restart loses no files.

### Phase B: accounts and spending
4. **Approval, owner does it:** upgrade Supabase and Vercel, open a Fly.io account, create a model provider key with a
   monthly spending limit. Keys are typed into each provider's own settings, never into chat or the repository.

### Phase C: database
5. Take a backup and record its id.
6. Run `first_launch.py` against the live project. Stop unless it reports `READY_FOR_APPROVAL_REVIEW` and the 22 files
   section 1 expects.
7. **Approval, naming the project and the record's digest:** apply those files in order, one transaction each, keeping a
   receipt per file.
8. Run `db_migrations.py detect`. All 24 must read `APPLIED`.

**Undo:** the tables are expected to be empty, so restore the backup or run the committed rollback files.

### Phase D: deploy
9. **Approval:** deploy the API and worker. Check `/health`, `/ready` and that `/version` shows the intended commit.
10. **Approval:** deploy the web app, then set its exact address in the API's allowed origins.
11. Confirm that requests with no token or a bad token are refused.

**Undo:** redeploy the previous image or web deployment. On the first launch, take it offline.

### Phase E: people
12. The owner and the second person sign up and confirm their email addresses.
13. **Approval, naming both accounts:** run `first_tenant.sql` to create the tenant and the two
    memberships. The owner then creates the first project in the app.
14. Turn off public sign-up. A stranger who signs up gets no access, but there is no reason to allow it.

### Phase F: prove it, then open
15. Run the eleven checks in section 7 of `production-activation.md`, then the real-model run in section 8.
16. Prove the parts that usually fail: restart the host mid-run, restore the backup into a scratch database, and confirm
    one tenant cannot read another's work.
17. Watch it for a week with test work only: failed jobs, errors, response times, disk use and model spend.
18. **Approval:** mark production `ACTIVE` and begin client work.

## 5. Stop conditions

Stop and report, rather than work around, if:
- the live database is unreadable, or differs from section 1;
- a migration fails;
- `/ready` lists any error;
- any cross-tenant check returns data;
- a log contains a key, token or password;
- a run on the real model reports `FALLBACK_DEGRADED`.

## 6. After launch, each as its own project

| Next | Unlocks | Needs |
|---|---|---|
| Publishing to one channel | Approved work reaches an audience | A provider choice, an account, consent records, and the controls in `production-activation.md` section 11 |
| Real analytics | Learning from results that are not typed in | A read-only analytics connection |
| Live web research | Evidence gathered by the agency itself | Network access that allows the protected fetcher |
| Remote file storage | More than one host | A reviewed storage adapter |
| Paid media | Ad campaigns | Budgets, approvals and a kill switch, last of all |

## 7. Known limits at launch

- One host: a failure means downtime until it restarts.
- Sign-in lasts for one access token, then asks again. The app does not store refresh tokens.
- Tenant separation is enforced by the API. Database rules are a second layer that the API's own role bypasses.
- `gpt-4o-mini` is the default model. Confirm it is still offered, and good enough, before step 15.

## 8. Decisions for the owner

1. Who is the second person who approves work?
2. Is a fixed cost of about 71 to 83 a month acceptable?
3. Is Fly.io acceptable as the API host?
