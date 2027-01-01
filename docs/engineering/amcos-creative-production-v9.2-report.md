# AMCOS Creative Production v9.2: pilot evidence

Scope: the SIGNAL_AND_SILENCE / FREQUENCY pilot (PR01 to PR06). PR07 ADAPT and PR08 EXPAND need separate authorization and are not built. How it works: `docs/avic.md`, "Constructions".

Status words: PASS (a named check exists and passed), PARTIAL (the stated part only), NOT_RUN (nothing exists to test here), NOT_APPLICABLE. Tests are in `services/langgraph/tests/` unless a path is given: **C** = `test_avic_construction.py`, **V** = `test_avic_versions.py`, **A** = `test_avic_api.py`, **E** = `apps/web/e2e/visuals.spec.ts`. Overlapping checks point to the same test on purpose.

## Required outputs

| Id | Status | Where |
|---|---|---|
| A01 brief, A02 expanded prompt, A03 compact prompt, A04 findings | PASS | `requirements.json`, `expanded-prompt.md`, `compact-prompt.txt`, `mapping.json` in the package; C `test_every_requirement_reaches_both_prompts`, `test_seeded_prompt_losses_are_all_detected` |
| A05 transferable visual grammar | PASS | `visual-grammar.json`; C `test_the_package_carries_a_reusable_grammar_without_the_artwork`. Derived from the recipe: no reference image was supplied, so nothing is claimed as observed. SG01 to SG10 are recorded as names only |
| A06 recipe, A07 base, A08 two variants, A09 previews | PASS | `runtime/avic/frequency/`; C geometry tests; V `test_base_and_two_alternatives_are_evaluated_from_their_bytes` |
| A10 comparison | PASS | V `test_alternatives_record_their_parent_and_differ_only_as_declared` |
| A11 reconstruction | PASS | C `test_another_process_rebuilds_the_same_bytes_from_the_capsule_alone`; V `test_reconstruction_is_independent_and_verified` |
| A12 package | PASS | V `test_package_is_complete_verified_and_detects_every_change` |
| A13 existing workflows | PASS | A, `test_avic.py`, `test_avic_contracts.py`; C `test_the_profile_refuses_other_words_sizes_brands_and_the_editorial_path` |
| A14 interface | PASS | E, the FREQUENCY journey |
| A15 no unauthorized effects | PASS | V `test_the_construction_modules_add_no_store_or_approval_path`; the seven gates |

## Gates

| Gate | Status | Limit |
|---|---|---|
| G1 source and authority | PARTIAL | Ownership and scope are tested (A route sweep, V other-project test). The two small text lines used the host's font, neither embedded nor licensed here; posters made after this report draw them as shapes (`lettering.py`) |
| G2 semantic preservation | PASS | Rule-based, levels E1 and E2. A reworded requirement is `UNVERIFIABLE`, not a pass |
| G3 structure and geometry | PASS | Read again from the SVG text |
| G4 rendered output | PASS | Measured from the bytes; the posters were also looked at |
| G5 identity and originality | PARTIAL | Palette, accent count and structure are measured. Originality and taste need a person |
| G6 functional behaviour | PARTIAL | Every built control is used in E. Responsive recomposition and motion are not built |
| G7 reconstruction | PASS | R1, R2 and R3 |
| G8 release integrity | PASS | A new version starts without approval or receipt |

## Test catalogue

| Ids | Status | Evidence or reason |
|---|---|---|
| T01, T02, T03, T05, T06 | NOT_RUN | The module texts, discipline profiles and presentation systems were not supplied, so they are not invented |
| T04, T09, T10, T11, T16, T38 | PASS | V package test |
| T07, T30, T31 | PASS | C `test_seeded_prompt_losses_are_all_detected`, which holds the seeded adversarial prompts of this pilot. The original seven records were not supplied |
| T08 | PASS | `scripts/verify_design_tokens.py`; the palette comes from `foundry.psem` |
| T12, T36 | PASS | As A13 |
| T13, T35 | PASS | A route sweep; V `test_another_projects_construction_cannot_be_compared_or_packed` |
| T14, T27, T34 | PASS | V `test_a_lost_renderer_never_verifies_a_reconstruction`, `test_without_a_renderer_a_construction_is_blocked_and_not_stored` |
| T15, T33, T40 | PASS | V `test_an_interrupted_change_is_detected_blocked_and_recovered_from_the_recipe`, `test_a_busy_renderer_does_not_replace_a_verified_receipt` |
| T17, T18, T19, T22, T23, T28 | PASS | C value, geometry, protected-region and sampling tests |
| T20, T39 | PASS | As A11; V `test_drawings_are_rendered_without_the_gpu_rasterizer` |
| T21 | PARTIAL | As G1 |
| T24, T25 | NOT_APPLICABLE | One fixed size and no motion in the pilot |
| T26 | PASS | E: keyboard activation and axe checks |
| T29 | PASS | As A10 |
| T32 | PASS | V `test_package_refuses_a_version_that_was_never_reconstructed` |
| T37 | PASS | C `test_references_are_recorded_but_never_reach_the_drawing` |
| IT01 to IT03 | PASS | A, `test_avic.py`; C recipe and profile refusal tests |
| IT04, IT20 | PASS | As T37; C `test_a_capsule_with_a_scene_or_another_recipe_does_not_pass` |
| IT05, IT06 | PASS | As T07 |
| IT07 to IT10 | PASS | C `test_damaged_geometry_is_caught_from_the_svg_bytes`, frequency and protected-region tests |
| IT11, IT12, IT18 | PASS | V `test_same_brief_again_reuses_every_stored_stage`; C cache identity test; as A11 |
| IT13, IT14 | PASS | V `test_a_new_version_inherits_neither_approval_nor_receipt`, `test_refused_changes_store_nothing` |
| IT15, IT16, IT17, IT19 | PASS | As T14, T13, T32 and A12 |

## Review questions

- **Q1 completion:** the receipt, the verified ZIP and the tests above, not the picture alone.
- **Q2 missing context:** original references and the historical module texts. They could change the visual grammar and the prompt modules.
- **Q3 conflicts:** the brief fixes amplitude 48 while the recipe allows other values; a change away from a fixed number is refused.
- **Q4 independent construction:** yes, authored paths and a formula; no reference reaches the drawing.
- **Q5 target:** a 2400 x 3600 SVG and PNG. Print production was not tested.
- **Q6 recovery:** `recompile` derives everything again from the recipe; writes carry the head they were based on and an idempotency key.
- **Q7 second operator:** yes, from `capsule.json` with this repository installed.

## Edge cases

E01, E02, E04, E06, E07, E09 and E10 are covered by the tests above. E03: a stale base is `409`, and a capsule from another compiler version is refused. E05: unknown recipe fields are refused; there is no migration. E08 and the taste part of E11 need a person.

## Found after the first version

| Found | Cause | Fix |
|---|---|---|
| An unchanged poster was sometimes reported as not rebuilt | Chromium's software GPU drew different edge pixels in 6 of 92 recorded renders of one SVG | Page content is drawn on the CPU: 80 of 80 renders identical. This applies to every raster preview, whose edge pixels change slightly once; WebGL is unaffected |
| A busy renderer replaced a verified receipt | A `BLOCKED` result was stored | It is returned, not stored |
| The package had no visual grammar file | Not built | `visual-grammar.json` |
| The rebuild read an undocumented environment variable | `PATH` was passed to the child, which does not need it | Not passed |
| Another style compiled under the name of a construction made it unreadable (found in review after the merge) | The old recipe outlived its brief | Refused as `NAME_TAKEN` before anything is stored |
| After recovery, the history and the package named the older recipe (same review) | Recovery renewed only the drawing stages | The history and the requirement mapping are renewed and checked |
| A rebuild that timed out still replaced a verified receipt (same review; the busy-renderer fix above did not cover it) | No answer was treated as a difference | `BLOCKED` with R3 `NOT_RUN`; the earlier receipt stays |
| A brief with "exactly 6 cycles behind the 9 letters" allowed 9 cycles (same review) | Every number in the sentence counted | Only numbers tied to cycles count |

The tolerance used to compare previews was not changed.

## Assumptions

- "Approved palette" means the server's PSEM projection.
- 6, 9 and 12 cycles are the permitted frequencies.
- No calibrated confidence figure exists for this work, so none is given.

## Rollback

Revert the pilot's commits. There is no migration and no stored data outside the project artifacts the pilot created.
