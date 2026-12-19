"""Site-level SEO checks: each finds what its task asks for and states what it cannot verify."""

from __future__ import annotations

import json

import pytest

from services.langgraph.agency.execution_fabric.adapters import seo_site
from services.langgraph.agency.execution_fabric.skills import FABRIC_SKILLS, VALIDATORS


def _page(title: str, body: str, head: str = "") -> str:
    return (f"<!doctype html><html lang='en'><head><title>{title}</title>{head}</head>"
            f"<body><h1>{title}</h1>{body}</body></html>")


def _run(skill_id: str, payload: dict) -> tuple[dict, list]:
    out = FABRIC_SKILLS[skill_id].skill.handler(payload)
    verdicts = [VALIDATORS[v](out, payload) for v in FABRIC_SKILLS[skill_id].skill.validator_ids]
    return json.loads(out["content"]), verdicts


def _rules(report: dict) -> set[tuple[str, str]]:
    return {(f["page"], f["rule"]) for f in report["findings"]}


def test_indexability_reads_robots_meta_a_supplied_robots_txt_canonicals_and_orphans():
    pages = {
        "/": _page("Home", "<a href='/services'>Services</a>"),
        "/services": _page("Services", "<a href='/'>Home</a>", "<meta name='robots' content='noindex, nofollow'>"),
        "/old": _page("Old", "", "<link rel='canonical' href='https://example.test/services'>"),
        "/private/a": _page("Private", "<a href='/'>Home</a>"),
    }
    report, verdicts = _run("seo_indexability_audit",
                            {"inputs": {"pages": pages, "robots_txt": "User-agent: *\nDisallow: /private/\n"}})
    assert all(v.passed for v in verdicts) and report["passed"] is False
    rules = _rules(report)
    assert {("/services", "robots-noindex"), ("/services", "robots-nofollow"), ("/old", "canonical-elsewhere"),
            ("/private/a", "robots-txt-disallow"), ("/old", "orphan-page"), ("/private/a", "orphan-page")} <= rules
    assert ("/", "orphan-page") not in rules and ("/", "robots-txt-disallow") not in rules
    assert report["index_status"] == {"status": "NOT_MEASURED", "detail": report["index_status"]["detail"]}
    assert report["robots_txt"] == "SUPPLIED" and "actual index coverage" in report["not_verified"]


def test_indexability_without_robots_txt_says_so_and_a_clean_page_passes():
    report, _ = _run("seo_indexability_audit", {"inputs": {"pages": {"/": _page("Home", "")}}})
    assert report["passed"] is True and report["findings"] == [] and report["robots_txt"] == "NOT_SUPPLIED"


def test_canonical_inventory_lists_each_canonical_and_flags_conflicts_and_duplicates():
    same = "<p>Identical service copy for two URLs.</p>"
    pages = {
        "/a": _page("Service", same, "<link rel='canonical' href='/a'>"),
        "/b": _page("Service", same, "<link rel='canonical' href='/b'>"),
        "/c": _page("Other", "<p>Different</p>", "<link rel='canonical' href='/a'><link rel='canonical' href='/c'>"),
        "/d": _page("Fourth", "<p>Fourth page</p>"),
    }
    report, verdicts = _run("seo_canonical_inventory", {"inputs": {"pages": pages}})
    assert all(v.passed for v in verdicts) and report["passed"] is False
    rules = _rules(report)
    assert {("/a", "duplicate-visible-text"), ("/b", "duplicate-title"), ("/c", "canonical-multiple"),
            ("/d", "canonical-missing")} <= rules
    assert [c["resolved_path"] for c in report["canonicals"]] == ["/a", "/b", None, None]
    assert "HTTP redirects and their chains" in report["not_verified"]


def test_duplicates_consolidated_by_one_canonical_are_information_not_errors():
    same = "<p>Same copy</p>"
    pages = {"/a": _page("Same", same, "<link rel='canonical' href='/a'>"),
             "/a-print": _page("Same", same, "<link rel='canonical' href='/a'>")}
    report, _ = _run("seo_canonical_inventory", {"inputs": {"pages": pages}})
    assert report["passed"] is True
    assert {f["severity"] for f in report["findings"] if f["rule"].startswith("duplicate-")} == {"info"}


def test_structured_data_values_must_appear_in_the_visible_text():
    ld = {"@context": "https://schema.org", "@type": "Product", "name": "Desk Lamp",
          "offers": {"@type": "Offer", "price": "49.00"}, "aggregateRating": {"ratingValue": "4.9", "reviewCount": 120}}
    head = f"<script type='application/ld+json'>{json.dumps(ld)}</script>"
    pages = {"/lamp": _page("Desk Lamp", "<p>Price: 49.00</p>", head),
             "/broken": _page("Broken", "", "<script type='application/ld+json'>{not json</script>"),
             "/untyped": _page("Untyped", "", "<script type='application/ld+json'>{\"name\": \"Untyped\"}</script>"),
             "/none": _page("None", "")}
    report, verdicts = _run("structured_data_audit", {"inputs": {"pages": pages}})
    assert all(v.passed for v in verdicts) and report["passed"] is False
    not_visible = {f["detail"].split(" = ")[0] for f in report["findings"] if f["rule"] == "jsonld-not-visible"}
    assert not_visible == {"JSON-LD item 1 aggregateRating.ratingValue", "JSON-LD item 1 aggregateRating.reviewCount"}
    rules = _rules(report)
    assert {("/broken", "jsonld-invalid"), ("/untyped", "jsonld-type-missing"), ("/none", "jsonld-absent")} <= rules
    assert report["items_per_page"] == {"/broken": 0, "/lamp": 1, "/none": 0, "/untyped": 1}


def test_structured_data_reads_graphs_and_script_text_is_not_visible_text():
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "Organization", "name": "Northwind"},
                                                      {"@type": "WebPage", "headline": "Only in script"}]}
    head = f"<script type='application/ld+json'>{json.dumps(ld)}</script>"
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": _page("Northwind", "", head)}}})
    assert [f["detail"] for f in report["findings"]] == [
        "JSON-LD item 2 headline = 'Only in script' does not appear in the visible page text"]


def test_visible_text_skips_hidden_elements_and_survives_an_unclosed_head():
    assert seo_site.visible_text("<html><head><title>T</title><body><p>Hi <b>there</b></p>"
                                 "<script>secret()</script></body></html>") == "hi there"


@pytest.mark.parametrize("skill_id", ["seo_indexability_audit", "seo_canonical_inventory", "structured_data_audit"])
def test_a_report_without_declared_limits_or_with_a_claimed_index_status_fails_its_validators(skill_id):
    payload = {"inputs": {"pages": {"/": _page("Home", "")}}}
    out = FABRIC_SKILLS[skill_id].skill.handler(payload)
    report = json.loads(out["content"])
    report["not_verified"] = []
    report["index_status"] = {"status": "INDEXED", "pages": 12}
    forged = {**out, "content": json.dumps(report)}
    failed = {v.validator_id for v in (VALIDATORS[i](forged, payload) for i in FABRIC_SKILLS[skill_id].skill.validator_ids)
              if not v.passed}
    expected = {"report_declares_limits"} | ({"seo_index_status_not_claimed"} if skill_id == "seo_indexability_audit" else set())
    assert failed == expected


@pytest.mark.parametrize("payload", [{"inputs": {}}, {"inputs": {"pages": {}}}, {"inputs": {"pages": {"/": 3}}}])
def test_malformed_inputs_are_refused(payload):
    for skill_id in ("seo_indexability_audit", "seo_canonical_inventory", "structured_data_audit"):
        with pytest.raises(ValueError):
            FABRIC_SKILLS[skill_id].skill.handler(payload)


@pytest.mark.parametrize(("context", "accepted"), [
    ("https://schema.org", True), ("http://schema.org/", True), ("https://www.schema.org", True),
    ("https://evil.test/schema.org", False), ("https://schema.org.evil.test", False), ("schema.org", False),
    ("javascript:schema.org", False), (None, False),
])
def test_a_schema_org_context_is_recognised_by_its_host_not_a_substring(context, accepted):
    ld = {"@type": "Organization", "name": "Northwind", **({"@context": context} if context is not None else {})}
    head = f"<script type='application/ld+json'>{json.dumps(ld)}</script>"
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": _page("Northwind", "", head)}}})
    assert any(f["rule"] == "jsonld-context" for f in report["findings"]) is not accepted


def _jsonld(data) -> str:
    return f"<script type='application/ld+json'>{json.dumps(data)}</script>"


def test_relative_canonicals_resolve_against_their_own_page_not_the_site_root():
    same = "<p>Identical copy in two folders.</p>"
    pages = {"/a/index.html": _page("Same", same, "<link rel='canonical' href='index.html'>"),
             "/b/index.html": _page("Same", same, "<link rel='canonical' href='index.html'>")}
    report, _ = _run("seo_canonical_inventory", {"inputs": {"pages": pages}})
    assert [c["resolved_path"] for c in report["canonicals"]] == ["/a/index.html", "/b/index.html"]
    assert {(f["page"], f["severity"]) for f in report["findings"] if f["rule"] == "duplicate-visible-text"} == {
        ("/a/index.html", "error"), ("/b/index.html", "error")}
    assert report["passed"] is False
    pages = {"/a/index.html": _page("A", "<a href='page.html'>p</a>", "<link rel='canonical' href='index.html'>"),
             "/a/page.html": _page("P", "<a href='index.html'>i</a>", "<link rel='canonical' href='page.html'>")}
    report, _ = _run("seo_indexability_audit", {"inputs": {"pages": pages}})
    assert report["findings"] == []


def test_numbers_match_whole_tokens_not_substrings_of_other_numbers():
    item = {"@context": "https://schema.org", "@type": "Product", "name": "Lamp",
            "offers": {"@type": "Offer", "price": "4.9"},
            "aggregateRating": {"@type": "AggregateRating", "ratingValue": 4.9, "reviewCount": 12}}
    page = _page("Lamp", "<p>Price: 14.99; 120 reviews; rating: 3.5</p>" + _jsonld(item))
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": page}}})
    flagged = {f["detail"].split(" = ")[0].split(" ")[-1] for f in report["findings"] if f["rule"] == "jsonld-not-visible"}
    assert flagged == {"offers.price", "aggregateRating.ratingValue", "aggregateRating.reviewCount"}
    assert report["passed"] is False
    page = _page("Lamp", "<p>Price: 4.90, 1,200 reviews, rating 4.9</p>" + _jsonld(
        {"@context": "https://schema.org", "@type": "Product", "name": "Lamp", "offers": {"price": "4.9"},
         "aggregateRating": {"ratingValue": "4.9", "reviewCount": "1200"}}))
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": page}}})
    assert report["findings"] == [] and report["passed"] is True


def test_a_name_matches_a_whole_word_not_part_of_another_word():
    page = _page("Lampshades", "" + _jsonld({"@context": "https://schema.org", "@type": "Product", "name": "Lamp"}))
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": page}}})
    assert [f["rule"] for f in report["findings"]] == ["jsonld-not-visible"]


def test_nested_offers_in_a_list_are_checked_and_too_deep_markup_fails_instead_of_passing():
    listing = {"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "item": {"@type": "Product", "name": "Lamp", "offers": [{"@type": "Offer", "price": "999"}]}}]}
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": _page("Lamp", "<p>price 49</p>" + _jsonld(listing))}}})
    assert any(f["rule"] == "jsonld-not-visible" and "price" in f["detail"] for f in report["findings"])
    deep: dict = {"@type": "Thing"}
    node = deep
    for _ in range(12):
        node["about"] = {"@type": "Thing"}
        node = node["about"]
    node["name"] = "Hidden"
    deep["@context"] = "https://schema.org"
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": _page("Hidden", _jsonld(deep))}}})
    assert [f["rule"] for f in report["findings"]] == ["jsonld-too-deep"] and report["passed"] is False


def test_a_graph_inside_an_array_keeps_its_own_context():
    block = [{"@context": "https://schema.org", "@graph": [{"@type": "Organization", "name": "Northwind"}]}]
    report, _ = _run("structured_data_audit", {"inputs": {"pages": {"/": _page("Northwind", _jsonld(block))}}})
    assert report["findings"] == [] and report["items_per_page"] == {"/": 1}
