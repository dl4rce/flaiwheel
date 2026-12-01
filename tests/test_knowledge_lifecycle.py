"""Lifecycle contract tests; all filesystem fixtures stay under the project."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import uuid

import pytest

from flaiwheel.knowledge_lifecycle import (
    AuthenticatedHuman, KnowledgeLifecycle, RevisionConflict,
)


@pytest.fixture
def catalog():
    root = Path.cwd() / (".lifecycle-test-" + uuid.uuid4().hex)
    root.mkdir()
    (root / "guide.md").write_text("---\nid: guide\nstatus: active\ndepends_on: [other]\n---\n# Guide\nA fact.\n")
    core = KnowledgeLifecycle(root, clock=lambda: datetime(2026, 12, 1, tzinfo=timezone.utc))
    try:
        yield core
    finally:
        shutil.rmtree(root)


HUMAN = AuthenticatedHuman("user:42")


def review(core, decision="verify", **kwargs):
    snapshot = core.inspect_document("guide.md")
    return core.review("guide.md", snapshot["revision"], decision, HUMAN,
                       "Human inspected the source", expected_review_heads=snapshot["review_heads"], **kwargs)


def event_file(core, event):
    return core.root / ".flaiwheel" / "knowledge-reviews" / (event["id"] + ".json")


def test_security_document_names_and_examples_are_legitimate(catalog):
    (catalog.root / "secret-scanning.md").write_text("# Examples\npassword=example\n")
    state = catalog.inspect_document("secret-scanning.md")
    assert state["lifecycle"] == "active"
    catalog.propose_review("secret-scanning.md", "Check password=example explanation", "Example, not a credential")
    assert len(catalog.list_documents()) == 2


def test_read_document_binds_normalized_content_to_revision(catalog):
    path = catalog.root / "guide.md"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    detail = catalog.read_document("guide.md")
    assert "\r" not in detail["content"]
    assert hashlib.sha256(detail["content"].encode()).hexdigest() == detail["revision"]
    assert {k: v for k, v in detail.items() if k != "content"} == catalog.inspect_document("guide.md")


def test_read_document_rejects_revision_race(catalog, monkeypatch):
    inspect = catalog.inspect_document

    def edit_then_inspect(path):
        (catalog.root / "guide.md").write_text("# Changed during detail read\n")
        return inspect(path)

    monkeypatch.setattr(catalog, "inspect_document", edit_then_inspect)
    with pytest.raises(RevisionConflict):
        catalog.read_document("guide.md")


def test_read_document_rejects_symlink(catalog):
    (catalog.root / "link.md").symlink_to(catalog.root / "guide.md")
    with pytest.raises(OSError):
        catalog.read_document("link.md")


def test_catalog_preserves_frontmatter_and_body(catalog):
    before = (catalog.root / "guide.md").read_bytes()
    state = catalog.inspect_document("guide.md")
    assert state["metadata"]["depends_on"] == ["other"]
    assert state["verification"] == "unverified"
    assert state["revision"] == hashlib.sha256(before).hexdigest()
    review(catalog)
    assert catalog.inspect_document("guide.md")["verification"] == "verified"
    assert (catalog.root / "guide.md").read_bytes() == before
    assert "A fact" not in json.dumps(catalog.list_documents())
    assert KnowledgeLifecycle(catalog.root).inspect_document("guide.md")["verification"] == "verified"


def test_canonical_line_endings_but_not_whitespace(catalog):
    revision = catalog.inspect_document("guide.md")["revision"]
    path = catalog.root / "guide.md"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert catalog.inspect_document("guide.md")["revision"] == revision
    path.write_bytes(path.read_bytes() + b" ")
    assert catalog.inspect_document("guide.md")["revision"] != revision


def test_proposals_are_pending_not_invalidation(catalog):
    review(catalog)
    proposal = catalog.propose_review("guide.md", "Possibly drifted", "Source reference ABC")
    state = catalog.inspect_document("guide.md")
    assert state["lifecycle"] == "active"
    assert state["verification"] == "needs_review"
    assert state["proposals"] == [proposal]
    assert catalog.eligible(state)
    assert not catalog.eligible(state, verified_only=True)
    review(catalog)
    assert catalog.inspect_document("guide.md")["proposals"] == []
    assert len(catalog.history("guide.md")["events"]) == 3


def test_same_revision_stale_human_cannot_clear_unseen_invalidation(catalog):
    stale = catalog.read_document("guide.md")
    review(catalog, "outdated")
    for heads in (stale["review_heads"], None):
        with pytest.raises(RevisionConflict):
            catalog.review("guide.md", stale["revision"], "verify", HUMAN,
                           "Read old view", expected_review_heads=heads)
    state = catalog.inspect_document("guide.md")
    assert state["lifecycle"] == "deprecated"
    assert len(catalog.history("guide.md")["events"]) == 1
    review(catalog)
    assert catalog.inspect_document("guide.md")["verification"] == "verified"


def test_proposal_after_snapshot_requires_observation_before_review(catalog):
    snapshot = catalog.read_document("guide.md")
    catalog.propose_review("guide.md", "Question", "Source reference")
    with pytest.raises(RevisionConflict):
        catalog.review("guide.md", snapshot["revision"], "verify", HUMAN,
                       "Old snapshot", expected_review_heads=snapshot["review_heads"])
    review(catalog)
    assert not catalog.inspect_document("guide.md")["proposals"]


def test_review_snapshot_reducer_matches_live_and_does_not_share_mutable_warnings(catalog):
    review(catalog)
    (catalog.root / "bad.md").write_text("---\nstatus: invalid\n---\n# Invalid\n")
    snapshot = catalog.review_snapshot()
    bad = catalog.inspect_document("bad.md", review_snapshot=snapshot)
    assert bad["warnings"]
    normal = catalog.inspect_document("guide.md", review_snapshot=snapshot)
    assert normal == catalog.inspect_document("guide.md")
    assert normal["warnings"] == [] and snapshot.warnings == ()
    normal["warnings"].append("caller mutation")
    assert catalog.inspect_document("guide.md", review_snapshot=snapshot)["warnings"] == []


def test_needs_review_request_survives_content_edits(catalog):
    review(catalog, "needs_review")
    (catalog.root / "guide.md").write_text("# Edited without a human decision\n")
    state = catalog.inspect_document("guide.md")
    assert state["verification"] == "needs_review"
    assert not state["changed_after_verification"]


def test_edit_expires_confirmation_and_rejects_stale_review(catalog):
    previous = review(catalog)
    (catalog.root / "guide.md").write_text("# Changed fact\n")
    assert catalog.inspect_document("guide.md")["verification"] == "unverified"
    with pytest.raises(RevisionConflict):
        catalog.review("guide.md", previous["revision"], "verify", HUMAN, "stale confirmation")
    assert len(catalog.history("guide.md")["events"]) == 1
    review(catalog)
    assert catalog.inspect_document("guide.md")["verification"] == "verified"


@pytest.mark.parametrize("replacement,lifecycle", [(None, "deprecated"), ("other.md", "superseded")])
def test_invalidation_survives_edits_until_deliberate_current_verify(catalog, replacement, lifecycle):
    (catalog.root / "other.md").write_text("# Replacement\n")
    review(catalog, "outdated", replacement=replacement)
    (catalog.root / "guide.md").write_text("# Incidental edit\n")
    state = catalog.inspect_document("guide.md")
    assert state["lifecycle"] == lifecycle
    assert state["verification"] == "unverified"
    assert state["reasons"]
    assert not catalog.eligible(state)
    assert catalog.eligible(state, current_only=False)
    assert len(catalog.list_documents()) == 1
    assert len(catalog.list_documents(current_only=False)) == 2
    review(catalog, "needs_review")
    assert catalog.inspect_document("guide.md")["lifecycle"] == lifecycle
    review(catalog)
    assert catalog.inspect_document("guide.md")["lifecycle"] == "active"


def test_due_date_is_not_falsity_or_expired_verification(catalog):
    review(catalog, owner="team:docs", review_due_at="2026-11-30T00:00:00Z")
    state = catalog.inspect_document("guide.md")
    assert state["owner"] == "team:docs"
    assert state["review_due"]
    assert state["verification"] == "verified"
    assert state["lifecycle"] == "active"
    assert catalog.eligible(state, verified_only=True)


def test_frontmatter_lifecycle_independent_of_verification(catalog):
    (catalog.root / "guide.md").write_text("---\nstatus: superseded\n---\nOld fact\n")
    assert catalog.inspect_document("guide.md")["lifecycle"] == "superseded"
    assert catalog.inspect_document("guide.md")["verification"] == "unverified"
    assert not catalog.list_documents()
    review(catalog, "needs_review")
    assert catalog.inspect_document("guide.md")["lifecycle"] == "superseded"


@pytest.mark.parametrize("actor", ["human", {"principal": "42"}, None])
def test_proposals_cannot_impersonate_human(catalog, actor):
    with pytest.raises(TypeError):
        catalog.review("guide.md", catalog.inspect_document("guide.md")["revision"], "verify", actor, "reason")
    assert catalog.history("guide.md")["events"] == []


@pytest.mark.parametrize("path", ["../guide.md", "/etc/passwd", ".git/config.md", ".flaiwheel/a.md", ".env.md", "guide.json"])
def test_private_and_escape_paths_rejected(catalog, path):
    with pytest.raises(ValueError):
        catalog.inspect_document(path)
    with pytest.raises(ValueError):
        catalog.propose_review(path, "reason", "evidence")


def test_document_and_directory_symlinks_rejected(catalog):
    (catalog.root / "link.md").symlink_to(catalog.root / "guide.md")
    (catalog.root / "linkdir").symlink_to(catalog.root, target_is_directory=True)
    for path in ["link.md", "linkdir/guide.md"]:
        with pytest.raises(OSError):
            catalog.inspect_document(path)
    assert [s["path"] for s in catalog.list_documents()] == ["guide.md"]
    with pytest.raises(ValueError):
        KnowledgeLifecycle(catalog.root / "linkdir")


def test_sidecar_symlink_never_followed(catalog):
    (catalog.root / ".flaiwheel").symlink_to(catalog.root, target_is_directory=True)
    with pytest.raises(OSError):
        catalog.propose_review("guide.md", "reason", "evidence")
    assert not (catalog.root / "knowledge-reviews").exists()


@pytest.mark.parametrize("text", ["-----BEGIN RSA PRIVATE KEY-----\nabc", "-----BEGIN OPENSSH PRIVATE KEY-----\nabc"])
def test_no_obvious_secrets_in_metadata_or_documents(catalog, text):
    with pytest.raises(ValueError):
        catalog.propose_review("guide.md", "reason", text)
    (catalog.root / "guide.md").write_text(text)
    with pytest.raises(ValueError):
        catalog.inspect_document("guide.md")
    assert not catalog.list_documents()


@pytest.mark.parametrize("kwargs", [
    {"decision": "active"}, {"review_due_at": "2026-01-01"},
    {"replacement": "guide.md"}, {"replacement": "absent.md"},
    {"replacement": "../other.md"}, {"owner": ""},
])
def test_invalid_review_has_no_published_event(catalog, kwargs):
    decision = kwargs.pop("decision", "verify")
    with pytest.raises((ValueError, OSError)):
        review(catalog, decision, **kwargs)
    assert catalog.history("guide.md")["events"] == []


def test_concurrent_local_writes_append_without_loss(catalog):
    with ThreadPoolExecutor(max_workers=5) as pool:
        events = list(pool.map(lambda n: catalog.propose_review("guide.md", f"reason {n}", "evidence"), range(12)))
    assert len({e["id"] for e in events}) == 12
    assert len(catalog.history("guide.md")["events"]) == 12
    originals = {event_file(catalog, e): event_file(catalog, e).read_bytes() for e in events}
    review(catalog)
    assert all(p.read_bytes() == b for p, b in originals.items())
    assert not list((catalog.root / ".flaiwheel" / "knowledge-reviews").glob("*.pending"))


def test_git_merged_concurrent_reviews_conflict_deterministically(catalog):
    first = review(catalog)
    second = review(catalog, "outdated")
    second["parents"] = []  # Simulate another Git branch, based on the same initial revision.
    event_file(catalog, second).write_text(json.dumps(second))
    state = catalog.inspect_document("guide.md")
    assert state["conflict"]
    assert state["verification"] == "needs_review"
    assert state["lifecycle"] == "deprecated"
    assert not catalog.eligible(state)
    # Deliberate reconciliation observes both branch tips, irrespective of timestamps.
    review(catalog)
    state = catalog.inspect_document("guide.md")
    assert not state["conflict"]
    assert state["verification"] == "verified"
    assert state["lifecycle"] == "active"
    assert len(catalog.history("guide.md")["events"]) == 3
    assert first["revision"] == second["revision"]


@pytest.mark.parametrize("damage", ["json", "schema", "ancestry", "symlink", "wrong_type"])
def test_corrupt_event_warns_and_never_grants_truth(catalog, damage):
    event = review(catalog)
    path = event_file(catalog, event)
    if damage == "json":
        path.write_text("{")
    elif damage == "symlink":
        path.unlink()
        path.symlink_to(catalog.root / "guide.md")
    else:
        if damage == "schema":
            event["schema"] = 2
        elif damage == "ancestry":
            event["parents"] = ["a" * 32]
        else:
            event["at"] = 123
        path.write_text(json.dumps(event))
    state = catalog.inspect_document("guide.md")
    assert state["warnings"]
    assert state["verification"] == "needs_review"
    assert not catalog.eligible(state)
    assert catalog.history("guide.md")["warnings"]
    with pytest.raises(ValueError):
        review(catalog)


def test_resolved_invalidation_does_not_resurrect_after_edit(catalog):
    review(catalog, "outdated")
    review(catalog)
    (catalog.root / "guide.md").write_text("# Revised again\n")
    state = catalog.inspect_document("guide.md")
    assert state["lifecycle"] == "active"
    assert state["verification"] == "unverified"


def test_invalid_frontmatter_status_fails_closed(catalog):
    (catalog.root / "guide.md").write_text("---\nstatus: [active]\n---\nFact\n")
    state = catalog.inspect_document("guide.md")
    assert state["lifecycle"] == "deprecated"
    assert state["warnings"]
    assert not catalog.eligible(state)


def test_cross_document_ancestry_is_not_confirmation(catalog):
    event = review(catalog)
    (catalog.root / "other.md").write_text("# Other\n")
    other = catalog.propose_review("other.md", "Question", "Source reference")
    event["parents"] = [other["id"]]
    event_file(catalog, event).write_text(json.dumps(event))
    state = catalog.inspect_document("guide.md")
    assert state["warnings"]
    assert state["verification"] == "needs_review"


def test_project_roots_are_isolated(catalog):
    project = catalog.root / "project-b"
    project.mkdir()
    (project / "guide.md").write_text("# Independent\n")
    review(catalog, "outdated")
    other = KnowledgeLifecycle(project)
    assert other.inspect_document("guide.md")["lifecycle"] == "active"
    assert other.history("guide.md")["events"] == []
