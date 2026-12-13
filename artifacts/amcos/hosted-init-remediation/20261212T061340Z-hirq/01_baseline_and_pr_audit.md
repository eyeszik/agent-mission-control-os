# Baseline and PR #369 audit

## Baseline (2026-12-12T06:13:40Z)

- master `4a27d8fc`.
- Isolated worktree created from origin/master. The main checkout was untouched.

| Tool | Status |
| --- | --- |
| git | available |
| gh 2.89.0 | available (REST via `gh api`; GraphQL is refused here) |
| psql | available |
| PostgreSQL | 16 binaries only; no PG 17 package was reachable |
| Python | 3.11 venv and 3.13 |
| Supabase MCP | available. The target project is not in the connected org |

Pre-change migration suite on master: 68 passed (`test_migration_{decision,detect,manifest,roundtrip}`).

## PR #369 (read-only inspection)

| Fact | Value |
| --- | --- |
| state | open, `draft=false`, `mergeable=false`, `mergeable_state=dirty` |
| head | `2256389b` (14 commits, 3 files, +327) |
| base_sha | `ec203de8`, which is not in the PR branch. Merge-base with master is `94bfc4ee` |
| title | "… (DRAFT — do not merge)". This contradicts the formal `draft=false` |
| superseded content | master already contains `production_readiness.md` and `production_initialization_manifest.md` via #346 (`c33ab5c9`), identical to the PR |
| unique delta | commit `2256389b` to `owner_approval.md` (+43/−13). It conflicts add/add with master |
| unresolved threads | 1 — Codex P2 on `production_readiness.md:107` (comment 4888764679). VALID; remediated on this branch |
| CI on head | CodeQL only (success). Main CI did not run on the conflicting PR |

**Recommendation (not executed; needs separate authorization):**

1. Convert #369 to a formal draft, or close it as superseded by #346.
2. Re-raise the `owner_approval.md` delta, together with this branch's remediation, as one new draft PR against master.
3. Keep the "DO NOT MERGE" instruction.
