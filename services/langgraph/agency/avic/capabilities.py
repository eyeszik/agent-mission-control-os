"""Capability registry: every AVIC capability, its state, and the tests that back the claim.

The matrix in ``docs/avic.md`` is generated from this table (``docs_table``), and a test checks that every
``IMPLEMENTED_VERIFIED`` / ``PARTIAL`` row names tests that exist, so the documentation cannot claim more than the
test suite proves. States: IMPLEMENTED_VERIFIED, PARTIAL, PROPOSED, BLOCKED, PROVIDER_GAP, NOT_ADDED.
"""

from __future__ import annotations

from typing import NamedTuple


class Capability(NamedTuple):
    name: str
    state: str
    limit: str
    tests: tuple[str, ...] = ()


CAPABILITIES: tuple[Capability, ...] = (
    Capability("ACE intent: classification, injection containment, effects never inferred", "IMPLEMENTED_VERIFIED",
               "Unicode-normalised scan copy (NFKC, invisible characters, lookalike letters); stored text untouched",
               ("test_intent_reuses_promptir_and_classifies_every_item", "test_prompt_injection_and_effects_are_data_not_policy",
                "test_intent_filter_survives_unicode_evasions",
                "test_intent_normalization_does_not_mangle_or_over_block_benign_text")),
    Capability("Output profiles: native editable / fidelity / illustrative", "IMPLEMENTED_VERIFIED",
               "raster refused in native profiles", ("test_scene_ir_rejects_raster_in_native_profile_and_dangling_references",)),
    Capability("HYBRID_SVG, RASTER_FINAL", "BLOCKED", "no raster generation provider; refused, never substituted",
               ("test_raster_and_hybrid_profiles_are_never_silently_substituted",)),
    Capability("SceneIR + deterministic SVG emitter", "IMPLEMENTED_VERIFIED", "same inputs give the same bytes",
               ("test_scene_is_deterministic_and_covers_every_requirement",)),
    Capability("Allowlist SVG validator (elements, attributes, local refs, ids, finite coords, ceilings)", "IMPLEMENTED_VERIFIED",
               "malicious and invalid documents rejected", ("test_malicious_or_invalid_svg_is_rejected",
                                                             "test_resource_ceilings_reject_oversized_and_deep_documents")),
    Capability("Editorial vertical slice (background, headline, motif, material object, lighting, annotation)",
               "IMPLEMENTED_VERIFIED", "`runtime/avic/demo/`", ("test_slice_renders_and_passes_independent_evaluation",)),
    Capability("Edits: inspect, recolor, change_text, set_geometry, validate", "IMPLEMENTED_VERIFIED",
               "exact text, protected geometry and off-palette edits refused",
               ("test_edits_are_bounded_by_brief_brand_and_protection",)),
    Capability("Edit concurrency: stale base and racing writers conflict instead of overwriting", "IMPLEMENTED_VERIFIED",
               "compare-and-set on the head hash read; the scene is the commit record",
               ("test_store_checks_the_head_it_was_computed_from", "test_an_edit_against_a_stale_base_conflicts_and_stores_nothing",
                "test_a_writer_that_slips_in_between_read_and_write_is_detected")),
    Capability("Crash recovery: stale derived stages detected, blocked from release, re-derived from the scene", "IMPLEMENTED_VERIFIED",
               "no transaction across stages; `consistency` + `recompile_asset`",
               ("test_a_crash_between_stage_writes_fails_closed_and_recompile_recovers",)),
    Capability("Independent evaluation (exact text, palette, accent budget, WCAG contrast, text fit estimate, nonblank, headline ink)",
               "IMPLEMENTED_VERIFIED", "reads SVG/PNG bytes, not the compiler objects",
               ("test_evaluator_reads_the_bytes_not_the_scene",)),
    Capability("Margin bands: content in the outer half-margin measured on rendered pixels", "IMPLEMENTED_VERIFIED",
               "reported as a defect with no automatic repair",
               ("test_margin_bands_see_ink_where_nothing_may_be", "test_pixels_catch_an_overflow_that_the_glyph_estimate_misses",
                "test_a_normal_slice_has_clean_margins")),
    Capability("Project OS persistence, lineage, approval, local release, approval non-inheritance, tamper detection, cache divergence",
               "IMPLEMENTED_VERIFIED", "service tests drive the real `/approvals/{id}/decide` route",
               ("test_project_os_lineage_approval_release_and_no_approval_inheritance",
                "test_tampered_stored_bytes_block_approval_and_release", "test_cache_divergence_is_rejected",
                "test_cross_tenant_and_out_of_scope_principals_are_denied")),
    Capability("H3 causal repair (contrast, palette, accent budget, text overflow, exact text)", "IMPLEMENTED_VERIFIED",
               "isolated re-render + independent re-evaluation, rollback, at most 3 attempts",
               ("test_h3_repairs_a_contrast_defect_with_an_isolated_render_and_independent_evaluation",
                "test_failed_repair_rolls_back_and_keeps_the_parent")),
    Capability("H3 automatic repair of blank renders and margin overflow", "PROPOSED",
               "reported as a defect with hypotheses; human review", ("test_detect_only_turns_failures_into_defects_and_reports_missing_evidence",)),
    Capability("H1 coarse-to-fine region reconstruction + linear-gradient fitting + Pareto", "PARTIAL",
               "measured fidelity vs Chromium render; stdlib CPU baseline",
               ("test_reconstruction_is_deterministic_native_and_improves_with_budget", "test_h1_measured_fidelity_with_real_render")),
    Capability("H1 DiffVG / LIVE / Bezier contour fitting / Jacobian constraint projection", "PROPOSED",
               "optional research dependencies not installed or licence-reviewed"),
    Capability("H2 governed brand mutation (approval required, protected invariants, rollback ref)", "IMPLEMENTED_VERIFIED",
               "`mutate_brand`", ("test_brand_mutations_need_approval_and_never_touch_protected_invariants",)),
    Capability("H4 reproducible variant branches, Pareto selection, no approval inheritance", "IMPLEMENTED_VERIFIED",
               "Chromium test + demo `variants.json`", ("test_h4_branches_keep_immutable_constraints_and_never_carry_approval",)),
    Capability("Style profiles: Post-Surrealist Editorial, Swiss Editorial Modernism, Technical Minimalism, Geometric Infographics",
               "IMPLEMENTED_VERIFIED", "the other 11 listed profiles are PROPOSED and refused",
               ("test_proposed_style_profiles_are_refused_not_approximated", "test_psem_profile_uses_the_one_psem_palette")),
    Capability("H5 material parameters with provenance; vector shading for 10 families; bounded vector texture",
               "IMPLEMENTED_VERIFIED", "palette-only shading; `physical_claim = NONE`",
               ("test_material_parameters_carry_provenance_and_make_no_physical_claim",)),
    Capability("Physically based material rendering / inverse rendering", "BLOCKED", "no physics backend"),
    Capability("Semantic reference analysis (subjects, styles)", "PROPOSED",
               "references contribute measured palettes only", ("test_references_are_hashed_measured_and_rights_gated",)),
    Capability("Video / motion", "PROVIDER_GAP", "belongs to cinematic/motion capabilities, not AVIC"),
    Capability("`/avic` API: tenant-scoped, operator-gated writes, idempotent, stale edits are 409, inert SVG serving",
               "IMPLEMENTED_VERIFIED", "brand is the server projection; client authority fields are rejected; route sweep covers every path",
               ("test_another_tenant_learns_nothing", "test_read_only_role_reads_but_cannot_write",
                "test_every_route_requires_authentication", "test_client_supplied_authority_is_rejected",
                "test_stored_svg_is_served_inert", "test_operator_path_edit_conflict_recovery_approval_release",
                "test_recorded_fixture_matches_live_responses")),
    Capability("Visual Compiler section in `/agency` (compile, inspect, edit, recover, request approval, release)", "IMPLEMENTED_VERIFIED",
               "browser test `apps/web/e2e/visuals.spec.ts` (axe WCAG 2.2 AA, stale-edit conflict, phone width); approval is decided in the queue",
               ("test_operator_path_edit_conflict_recovery_approval_release",)),
    Capability("Style profile: Contemporary Typographic Poster (pilot: FREQUENCY, 2400x3600)", "IMPLEMENTED_VERIFIED",
               "nine authored title letters, small text drawn as shapes, eight versioned operators; any other word or size is refused",
               ("test_the_svg_holds_24_true_sine_lines_and_the_authored_word", "test_geometry_checks_pass_for_every_allowed_frequency",
                "test_damaged_geometry_is_caught_from_the_svg_bytes", "test_protected_regions_cut_lines_and_refuse_letters",
                "test_the_profile_refuses_other_words_sizes_brands_and_the_editorial_path",
                "test_base_and_two_alternatives_are_evaluated_from_their_bytes")),
    Capability("Requirement preservation: brief to expanded and compact prompt with loss detection", "PARTIAL",
               "proves presence, wording and protected values (E1/E2); a paraphrase is UNVERIFIABLE and needs a person",
               ("test_every_requirement_reaches_both_prompts", "test_seeded_prompt_losses_are_all_detected",
                "test_a_paraphrase_is_neither_passed_nor_called_a_loss")),
    Capability("Controlled change of one recipe parameter, with parentage, locks and measured comparison", "IMPLEMENTED_VERIFIED",
               "cycles, amplitude, phase, letter weight; a value that departs from the brief is refused",
               ("test_one_changed_frequency_changes_only_lines_letters_and_the_parameter_line", "test_refused_changes_store_nothing",
                "test_alternatives_record_their_parent_and_differ_only_as_declared",
                "test_a_new_version_inherits_neither_approval_nor_receipt",
                "test_an_interrupted_change_is_detected_blocked_and_recovered_from_the_recipe")),
    Capability("Region inspection: requirement, prompt line, operators, parameters and checks of every object", "IMPLEMENTED_VERIFIED",
               "recorded facts only; anything unrecorded is UNKNOWN",
               ("test_regions_point_to_recorded_origins_and_unknown_stays_unknown", "test_region_inspection_resolves_to_the_brief")),
    Capability("Reconstruction in a separate process from the recipe alone", "IMPLEMENTED_VERIFIED",
               "SVG byte-identical; the preview is compared within the renderer tolerance; posters saved before the small text became shapes "
               "still use the host's font for it",
               ("test_another_process_rebuilds_the_same_bytes_from_the_capsule_alone", "test_reconstruction_is_independent_and_verified",
                "test_a_lost_renderer_never_verifies_a_reconstruction")),
    Capability("Construction package: complete, verified ZIP for local download", "IMPLEMENTED_VERIFIED",
               "refused until every mandatory file is current and reconstructed; not an approval or a release",
               ("test_package_is_complete_verified_and_detects_every_change", "test_package_reader_rejects_unsafe_and_altered_archives",
                "test_package_refuses_a_version_that_was_never_reconstructed")),
    Capability("Visual notes: a criterion pinned to one exact proof and checked on a genuine later version", "IMPLEMENTED_VERIFIED",
               "constructions only; a verdict is about one version at one stated size in the brief's placement and approves nothing else",
               ("test_a_note_survives_its_successor_and_the_ai_verdict_stays_on_the_reviewed_version", "test_a_decision_on_r2_cannot_attach_to_r3",
                "test_only_genuine_successors_are_candidates", "test_missing_duplicated_and_replaced_elements_need_a_new_mark",
                "test_changed_bytes_are_refused", "test_without_a_size_a_note_is_an_observation_and_gets_no_verdict",
                "test_another_mark_does_not_open_a_second_check_of_the_same_version", "test_marks_sent_at_the_same_moment_open_one_check",
                "test_a_changed_picture_alone_ends_a_waiting_check",
                "test_an_alternative_keeps_its_parent_when_the_parent_moves_on_while_it_renders")),
    Capability("AI second reader for visual notes", "PARTIAL",
               "local model only (`AMC_AVIC_OBSERVER_MODEL`), off by default; a print is imitated in size only; identity, inputs and binding are tested with a stand-in "
               "model, and no real model's judgement of legibility has been measured",
               ("test_one_decision_by_someone_else_and_never_by_the_requester", "test_the_reviewer_runs_only_on_this_host",
                "test_the_reviewer_sees_only_what_resolves_at_viewing_size")),
    Capability("Construction adapted to other formats, and the other eleven SIGNAL_AND_SILENCE pieces", "NOT_ADDED",
               "nothing is stretched or substituted"),
    Capability("Bounded render concurrency", "IMPLEMENTED_VERIFIED", "`AMC_AVIC_RENDER_CONCURRENCY` (default 2); no slot in time is BLOCKED",
               ("test_render_capacity_is_bounded_and_reported",)),
)

STATES = {"IMPLEMENTED_VERIFIED", "PARTIAL", "PROPOSED", "BLOCKED", "PROVIDER_GAP", "NOT_ADDED"}
MARK_BEGIN, MARK_END = "<!-- avic-capabilities:begin -->", "<!-- avic-capabilities:end -->"


def docs_table() -> str:
    rows = ["| Capability | State | Evidence / limit |", "|---|---|---|"]
    for c in CAPABILITIES:
        evidence = c.limit + (f" (tests: {', '.join(f'`{t}`' for t in c.tests)})" if c.tests else "")
        rows.append(f"| {c.name} | {c.state} | {evidence} |")
    return "\n".join(rows)


__all__ = ["CAPABILITIES", "Capability", "MARK_BEGIN", "MARK_END", "STATES", "docs_table"]
