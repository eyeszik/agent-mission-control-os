# Council constraints: the offline coherence gate

`services/langgraph/constraints-council.txt` pins every package of the optional council extra
(CrewAI, AutoGen, MCP) to one exact version. The Mission Council and Dependency audit CI jobs
install `amc-langgraph[dev,council]` through it. When one pin stops satisfying what another
pinned package requires, pip fails with `ResolutionImpossible`, and both jobs go red on every
branch.

Six Dependabot bumps did this in a row: #380 (json-repair), #398 (pydantic-core), #419 (rich),
#420 (protobuf), #426 (json5) and #430 (openai). Each one was a single-line bump of a package
that another pinned package constrains. pip reports only the first conflict it finds, needs
network access and a full resolve, and its error doesn't say which pin to restore.

## The gate

```bash
python scripts/verify_council_constraints.py            # PASS/FAIL, exit 0/1 (2 = cannot decide)
python scripts/verify_council_constraints.py --json     # machine-readable report
python scripts/verify_council_constraints.py --apply    # restore known-good pins in place
python scripts/verify_council_constraints.py --strict   # also fail on stale entries and unresolved pins
```

It reads three files and needs no network and no council install. It runs
in about 0.1 s and prints how many edges it checked:

| Stage | What happens |
|---|---|
| Ingest | Exact `name==version` pins (anything else is refused), the Requires-Dist snapshot `constraints-council.requires.json`, and amc-langgraph's base, `dev` and `council` requirements from `pyproject.toml`. |
| Graph | One edge per requirement of each pinned package, plus the root's requirements. Names are PEP 503-normalized (`tomli_w` = `tomli-w`). |
| Reason | Extras are propagated to a fixpoint (`litellm[proxy]` enables litellm's `extra == "proxy"` requirements). Markers are evaluated for the environment recorded in the snapshot (CPython 3.11 on Linux, the CI target), not for the machine running the gate. Every active edge into a pinned package must contain the pin. |
| Mutate | `--apply` rewrites each conflicting pin to the snapshot's recorded version, and only when that version satisfies the violated requirement. Comments and every other line stay untouched. |
| Validate | The snapshot must cover exactly the pinned set. Any other result exits 2 (fail closed). |
| Compile | Text or JSON. Each conflict names the constraining package and version, the violated specifier, the known-good pin, and the commit that introduced the bad pin. That commit is the newest one whose own version of the file contains the pin; a commit that removed the line is not counted. |

Run against master after #426 and #430, the gate reports all three violated edges at once
(crewai on json5, and crewai and instructor on openai). Each one names its Dependabot PR.
`--apply` then produces exactly the fix that #431 made by hand. All six historical bumps fail
the gate when replayed, and a compatible bump (jsonpointer 3.12 → 3.13) passes.

## What the gate does not prove

- **A bumped package's own new requirements.** When a pin moves, the snapshot still holds that
  package's requirements at the old version. The gate checks every edge *into* the bumped
  package, which is where all six historical breaks were, and lists the package as a `note`.
  Edges *out of* the new version are checked by the Mission Council job's real install.
  `--strict` turns a stale entry into a failure.
- **Availability.** Whether a version exists on PyPI for the target platform is pip's job.
- **Unresolved pins.** A pin that the council install never resolves has no effect: pip only
  applies a constraint to a package it installs. The regenerated snapshot records such pins under
  `unresolved`, and the gate lists them in every report (a failure under `--strict`). Remove them
  rather than keep them. The constraints file once carried 19, all reachable only through extras
  nothing enables (crewai's `chromadb`, uvicorn's `standard`, cryptography's `ssh`); they were
  removed after a fresh install with and without them gave the same 151 packages. The Dependency audit
  job ignores only the advisory listed in `docs/mission-council.md`, so a pin that brings a vulnerable version back fails it.

## Regenerating the snapshot

After any intentional change to the constraints file (for example a crewai upgrade, or once a
batch of Dependabot bumps has merged; `--strict` lists what is out of date), install
the council extra exactly as CI does, on Python 3.11, then regenerate:

```bash
python -m pip install -e "./services/langgraph[dev,council]" -c services/langgraph/constraints-council.txt
python scripts/verify_council_constraints.py --regenerate
```

Regeneration refuses to run, and leaves the snapshot alone, if any installed version differs from
its pin or if a pinned package that the install requires is missing.

## Related

- `docs/mission-council.md` explains what the council extra is for.
- `.github/dependabot.yml` holds the ignore entries that keep each known-incompatible major or
  minor version from being proposed again.
