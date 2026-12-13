"""Brand book page previews: a stored preview always exists for a measured page and always shows the page as stored.

Regression witnesses for three faults left in the build after the run-900 fix (#283, #308, #312):

* R1  a capture the browser named but never wrote counted as a preview, so the page was cached as measured with no
      preview and every later build reused it: page preview 404, permanently.
* R2  a page cached as measured without a preview (a record written before #283, or a ``capture=False`` build) was
      reused by capturing builds without one: page preview 404, permanently.
* R3  a page re-rendered by the overflow ladder kept the screenshot of its first, overflowing render.

The browser is a stand-in for ``measure_layout`` that returns the runner's real measurement shape, so these tests need
no Chromium and reproduce each fault deterministically.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from services.langgraph.agency.vnexus.brandbook import service as bookservice
from services.langgraph.agency.vnexus.brandbook.manifest import Mode
from services.langgraph.agency.vnexus.genome import Scope
from services.langgraph.security.auth import Principal
from services.langgraph.tests._project_os_support import client
from services.langgraph.tests import test_vnexus_brandbook as booktests

approved_world = booktests.approved_world      # the shared fixture: an approved genome in a fresh tenant
_build = booktests._build

SECTION = re.compile(r'<section[^>]*\bdata-page="([^"]+)"')
PNG = b"\x89PNG\r\n\x1a\n"


class StandInBrowser:
    """measure_layout with the runner's result shape. ``unwritten`` pages are named as captured but never written;
    ``overflow_first`` pages overflow on their first (attempt 0) render only. Each written capture records its run."""

    def __init__(self, *, unwritten: tuple[str, ...] = (), overflow_first: tuple[str, ...] = ()):
        self.unwritten, self.overflow_first = set(unwritten), set(overflow_first)
        self.calls: list[tuple[str, bool, list[str]]] = []

    def __call__(self, html: str, *, width: int, height: int, out_dir: Path, capture: bool = False, **_: object) -> dict:
        out_dir.mkdir(parents=True, exist_ok=True)
        ids = SECTION.findall(html)
        self.calls.append((out_dir.name, capture, ids))
        first_attempt = out_dir.name.startswith("m0-")
        pages = [self._page(i, overflow=first_attempt and i.split("-")[0] in self.overflow_first) for i in ids]
        captures, written = self._capture(ids, out_dir) if capture else ({}, [])
        findings = ["MISSING_CAPTURE"] if capture and len(written) != len(captures) else []
        return {"status": "FAILED" if findings else "PASSED", "pages": pages, "captures": captures,
                "findings": findings, "output_files": written}

    def _capture(self, ids: list[str], out_dir: Path) -> tuple[dict[str, str], list[str]]:
        captures, written = {}, []
        for i in ids:
            captures[i] = f"page-{i}.png"
            if i.split("-")[0] not in self.unwritten:
                (out_dir / captures[i]).write_bytes(PNG + f"run={out_dir.name}".encode())
                written.append(captures[i])
        return captures, written

    @staticmethod
    def _page(section_id: str, *, overflow: bool) -> dict:
        return {"id": section_id, "overflow_count": 1 if overflow else 0, "overflow": ["div.body"] if overflow else [],
                "clipped": [], "copies": {}, "small": [], "overlaps": [], "marks": [], "status_labelled": True, "footer": ""}


def _use(monkeypatch, browser: StandInBrowser) -> StandInBrowser:
    from services.langgraph.agency.visual import browser as browsermod

    monkeypatch.setattr(browsermod, "probe_browser", lambda: {"available": True, "blockers": [], "chromium": "stand-in"})
    monkeypatch.setattr(browsermod, "measure_layout", browser)
    bookservice.clear_cache()
    return browser


def _preview(w, page_id: str):
    q = {"scope": "brand", "scope_ref": w["brand"], "project_id": w["owner"], "mode": "PREVIEW"}
    return client.get(f"/vnexus/brands/{w['brand']}/brandbook/pages/{page_id}/preview.png", params=q)


def _measured_on(browser: StandInBrowser, page_id: str) -> list[str]:
    return [name for name, _capture, ids in browser.calls if any(i.split("-")[0] == page_id for i in ids)]


def test_r1_a_named_but_unwritten_capture_is_not_a_preview_and_the_next_build_recovers(approved_world, monkeypatch):
    w, _v, _doc = approved_world
    _use(monkeypatch, StandInBrowser(unwritten=("p06",)))
    first = _build(w)
    assert _preview(w, "p06").status_code == 404
    assert "p06" in first.get("capture_failures", {}), first.get("capture_failures")
    healthy = _use(monkeypatch, StandInBrowser())
    _build(w)
    assert _measured_on(healthy, "p06"), "p06 was reused as measured although it never had a preview"
    png = _preview(w, "p06")
    assert png.status_code == 200 and png.content.startswith(PNG)


def test_r2_a_page_cached_without_a_preview_is_measured_again_by_a_capturing_build(approved_world, monkeypatch):
    w, _v, _doc = approved_world
    alice = Principal(user_id="alice", tenant_id=w["tenant"], role="editor", allowed_project_ids=frozenset({"*"}))
    _use(monkeypatch, StandInBrowser())
    bookservice.build(alice, w["brand"], scope=Scope.BRAND, scope_ref=w["brand"], project_id=w["owner"],
                      mode=Mode.PREVIEW, capture=False)          # pages stored as measured, with no preview at all
    assert _preview(w, "p06").status_code == 404
    healthy = _use(monkeypatch, StandInBrowser())
    _build(w)
    assert _measured_on(healthy, "p06"), "a capturing build reused a page that has no stored preview"
    assert _preview(w, "p06").status_code == 200


def test_r2_pages_that_have_their_preview_are_still_reused(approved_world, monkeypatch):
    w, _v, _doc = approved_world
    _use(monkeypatch, StandInBrowser())
    _build(w)
    again = _use(monkeypatch, StandInBrowser())
    rebuilt = _build(w)
    assert again.calls == [] and rebuilt["telemetry"]["pages_rendered"] == 0
    assert _preview(w, "p06").status_code == 200


def test_r3_a_page_fixed_by_the_overflow_ladder_previews_its_final_render(approved_world, monkeypatch):
    w, _v, _doc = approved_world
    browser = _use(monkeypatch, StandInBrowser(overflow_first=("p06",)))
    _build(w)
    runs = _measured_on(browser, "p06")
    assert len(runs) >= 2 and runs[0].startswith("m0-") and runs[-1].startswith("m1-"), runs
    png = _preview(w, "p06")
    assert png.status_code == 200 and png.content == PNG + f"run={runs[-1]}".encode(), png.content[:40]


@pytest.mark.parametrize("unwritten", [("p06",), ()])
def test_a_preview_build_never_stores_a_measured_page_without_its_preview(approved_world, monkeypatch, unwritten):
    w, _v, _doc = approved_world
    _use(monkeypatch, StandInBrowser(unwritten=unwritten))
    _build(w)
    base = bookservice._base(w["brand"], Scope.BRAND, w["brand"], Mode.PREVIEW)
    record = bookservice._read(w["owner"], f"{base}-p06")
    import json

    measured = json.loads(record[0])["measured"]
    has_preview = bookservice._read(w["owner"], f"{base}-p06-preview") is not None
    assert measured is has_preview, (measured, has_preview)
