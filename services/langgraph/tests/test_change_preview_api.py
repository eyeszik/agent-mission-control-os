"""WP04: the C02 preview over HTTP, and a revision bound to the preview it was shown.

The client never sends a preview. It sends back the ``preview_hash`` it was
shown; the server recomputes the preview for the exact edit inside the
revision's transaction and refuses (409 STALE_BASIS) unless the hashes agree.
"""

from __future__ import annotations

import pytest

from _project_os_support import as_user, client, export_root, new_project  # noqa: F401


@pytest.fixture(autouse=True)
def _designer(monkeypatch, export_root):  # noqa: F811
    as_user(monkeypatch, "designer-1")


def _artifact(pid: str, key: str, artifact_type: str, text: str, **extra) -> dict:
    response = client.post(f"/projects/{pid}/artifacts", json={"artifact_key": key, "artifact_type": artifact_type, "content_text": text, **extra})
    assert response.status_code == 201, response.text
    return response.json()["artifact"]


def _graph() -> tuple[str, dict, dict]:
    pid = new_project("Preview API")["project_id"]
    core = _artifact(pid, "brand-core", "brand_core", "voice: calm")
    copy = _artifact(pid, "hero-copy", "copy_variant", "Hello", depends_on=[core["artifact_id"]])
    return pid, core, copy


def _preview(pid: str, aid: str, **body) -> dict:
    response = client.post(f"/projects/{pid}/artifacts/{aid}/preview", json=body)
    assert response.status_code == 200, response.text
    return response.json()["preview"]


def _revise(pid: str, aid: str, **body):
    return client.post(f"/projects/{pid}/artifacts/{aid}/revisions", json=body)


def test_preview_route_reports_the_blast_radius_and_writes_nothing():
    pid, core, copy = _graph()
    preview = _preview(pid, core["artifact_id"], content_text="voice: bold")
    assert preview["schema_version"] == "amc-change-preview/v1"
    assert preview["subject_ref"]["ref"] == core["artifact_id"] and preview["subject_ref"]["version"] == 1
    assert [a["artifact_id"] for a in preview["affected"]] == [copy["artifact_id"]]
    assert preview["coverage"] == "COMPLETE"
    history = client.get(f"/projects/{pid}/artifacts/{core['artifact_id']}/history").json()["versions"]
    assert [v["version"] for v in history] == [1]
    assert _preview(pid, core["artifact_id"], content_text="voice: bold") == preview  # deterministic


def test_preview_of_another_projects_artifact_is_not_found():
    _, core, _ = _graph()
    other = new_project("Elsewhere")["project_id"]
    response = client.post(f"/projects/{other}/artifacts/{core['artifact_id']}/preview", json={"content_text": "x"})
    assert response.status_code == 404


def test_revision_with_the_shown_preview_hash_is_applied():
    pid, core, copy = _graph()
    preview = _preview(pid, core["artifact_id"], content_text="voice: bold")
    applied = _revise(pid, core["artifact_id"], expected_version=1, content_text="voice: bold", expected_preview_hash=preview["preview_hash"])
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["artifact"]["version"] == 2
    assert {a["artifact_id"] for a in body["blast_radius"]["affected"]} == {copy["artifact_id"]}


def test_revision_of_a_different_edit_than_previewed_is_refused():
    pid, core, _ = _graph()
    preview = _preview(pid, core["artifact_id"], content_text="voice: bold")
    refused = _revise(pid, core["artifact_id"], expected_version=1, content_text="voice: loud", expected_preview_hash=preview["preview_hash"])
    assert refused.status_code == 409 and refused.json()["detail"].startswith("STALE_BASIS")
    history = client.get(f"/projects/{pid}/artifacts/{core['artifact_id']}/history").json()["versions"]
    assert [v["version"] for v in history] == [1]


def test_revision_after_the_graph_changed_is_refused_until_recomputed():
    pid, core, _ = _graph()
    preview = _preview(pid, core["artifact_id"], content_text="voice: bold")
    _artifact(pid, "late-ad", "copy_variant", "Late", depends_on=[core["artifact_id"]])
    stale = _revise(pid, core["artifact_id"], expected_version=1, content_text="voice: bold", expected_preview_hash=preview["preview_hash"])
    assert stale.status_code == 409 and stale.json()["detail"].startswith("STALE_BASIS")
    fresh = _preview(pid, core["artifact_id"], content_text="voice: bold")
    assert fresh["preview_hash"] != preview["preview_hash"] and len(fresh["affected"]) == 2
    applied = _revise(pid, core["artifact_id"], expected_version=1, content_text="voice: bold", expected_preview_hash=fresh["preview_hash"])
    assert applied.status_code == 200, applied.text


def test_malformed_preview_hash_is_rejected_by_validation():
    pid, core, _ = _graph()
    bad = _revise(pid, core["artifact_id"], expected_version=1, content_text="x", expected_preview_hash="not-a-hash")
    assert bad.status_code == 422


def test_revision_without_a_preview_hash_keeps_working():
    pid, core, _ = _graph()
    assert _revise(pid, core["artifact_id"], expected_version=1, content_text="voice: bold").status_code == 200
