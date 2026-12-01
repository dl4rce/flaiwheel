"""Disposable catalog scaling, snapshot pagination and conservative health tasks."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
from unittest.mock import patch
import uuid

import pytest

from flaiwheel.knowledge_catalog import InvalidCursor, KnowledgeCatalog, StaleCatalog
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle


@pytest.fixture
def root():
    path = Path.cwd() / (".knowledge-catalog-" + uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path)


def seed(root, count=1000):
    for number in range(count):
        (root / f"guide-{number:04}.md").write_text(
            f"---\nstatus: active\nid: guide-{number}\n---\n# Guide {number}\nPrivate full body {number}.\n")


def review(core, path, decision="verify", **kwargs):
    state = core.inspect_document(path)
    return core.review(path, state["revision"], decision, AuthenticatedHuman("admin"),
                       "Checked source", expected_review_heads=state["review_heads"], **kwargs)


def test_thousand_documents_event_store_once_per_build_and_zero_content_reads_on_cached_pages(root):
    seed(root)
    catalog = KnowledgeCatalog(root)
    with patch.object(catalog.core, "_read_events", wraps=catalog.core._read_events) as events:
        first = catalog.page(project="one")
        assert events.call_count == 1
    assert first["items"] == [] and first["total"] == 0
    assert first["counts"]["all"] == first["counts"]["unverified"] == 1000
    assert first["counts"]["attention"] == 0
    assert first["limit"] == 25
    with patch.object(catalog.core, "_document", side_effect=AssertionError("cached document content read")), \
         patch.object(catalog.core, "_read_events", side_effect=AssertionError("cached event read")):
        page = catalog.page(project="one", filter="all")
        assert len(page["items"]) == 25
        snapshot = page["snapshot"]
        paths = []
        while True:
            assert page["snapshot"] == snapshot
            assert page["counts"] == first["counts"]
            paths.extend(item["path"] for item in page["items"])
            if not page["next_cursor"]:
                break
            page = catalog.page(project="one", filter="all", cursor=page["next_cursor"])
        assert paths == [f"guide-{n:04}.md" for n in range(1000)]
        query = catalog.page(project="one", filter="all", q="Guide 999")
        assert query["total"] == 1
        assert query["counts"] == first["counts"]
        serialized = json.dumps(query)
        assert not any(key in query["items"][0] for key in
                       ("content", "metadata", "proposals", "events", "review_heads", "revision"))
        assert "Private full body" not in serialized


def test_filters_counts_changed_due_conflict_proposal_and_unverified_not_urgent(root):
    seed(root, 7)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    core = KnowledgeLifecycle(root, clock=lambda: now)
    review(core, "guide-0000.md")
    review(core, "guide-0001.md", review_due_at=(now - timedelta(days=1)).isoformat())
    review(core, "guide-0002.md")
    (root / "guide-0002.md").write_text("# Changed after verification\n")
    core.propose_review("guide-0003.md", "Question", "Large evidence " * 1000)
    event = review(core, "guide-0004.md")
    second = review(core, "guide-0004.md", "outdated")
    second["parents"] = []
    (root / ".flaiwheel/knowledge-reviews" / (second["id"] + ".json")).write_text(json.dumps(second))
    review(core, "guide-0005.md", "needs_review")
    catalog = KnowledgeCatalog(root, clock=lambda: now)
    result = catalog.page(project="one")
    assert result["counts"] == {"all": 7, "attention": 5, "unverified": 2, "verified": 2,
                                 "needs_review": 3, "overdue": 1, "changed": 1,
                                 "conflicts": 1, "warnings": 1, "inactive": 1}
    assert {item["path"] for item in result["items"]} == {f"guide-{n:04}.md" for n in range(1, 6)}
    assert "Large evidence" not in json.dumps(result)
    assert event["id"] not in json.dumps(result)
    for filter, expected in (("verified", 2), ("unverified", 2), ("needs_review", 3),
                             ("overdue", 1), ("changed", 1), ("conflicts", 1), ("inactive", 1)):
        assert catalog.page(project="one", filter=filter)["total"] == expected


def test_writes_external_git_style_changes_refresh_and_expiration_invalidate_cursors(root):
    seed(root, 30)
    catalog = KnowledgeCatalog(root)
    first = catalog.page(project="one", filter="all")
    cursor = first["next_cursor"]
    core = KnowledgeLifecycle(root)
    core.propose_review("guide-0000.md", "Check this", "Source reference")
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=cursor)
    fresh = catalog.page(project="one")
    assert fresh["total"] == 1 and fresh["items"][0]["proposal_count"] == 1
    page = catalog.page(project="one", filter="all")
    review(core, "guide-0000.md")
    assert catalog.page(project="one")["total"] == 0
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=page["next_cursor"])
    for change in (lambda: (root / "guide-0001.md").write_text("# Git changed title\n"),
                   lambda: (root / "guide-0002.md").unlink(),
                   lambda: (root / "new.md").write_text("# Git added\n")):
        page = catalog.page(project="one", filter="all")
        change()
        with pytest.raises(StaleCatalog):
            catalog.page(project="one", filter="all", cursor=page["next_cursor"])
    page = catalog.page(project="one", filter="all")
    refreshed = catalog.page(project="one", filter="all", refresh=True)
    assert refreshed["snapshot"] != page["snapshot"]
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=page["next_cursor"])
    catalog.lifetime = 0
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=refreshed["next_cursor"])


def test_cursors_bind_query_filter_limit_project_and_reject_tampering(root):
    seed(root, 30)
    catalog = KnowledgeCatalog(root)
    cursor = catalog.page(project="one", filter="all")["next_cursor"]
    for changes in ({"project": "two"}, {"q": "guide"}, {"filter": "unverified"}, {"limit": 10}):
        args = {"project": "one", "filter": "all", "cursor": cursor, **changes}
        with pytest.raises(InvalidCursor):
            catalog.page(**args)
    for value in ("", "garbage", cursor[:-5], "../x", "x" * 5000):
        with pytest.raises(InvalidCursor):
            catalog.page(project="one", filter="all", cursor=value)
    restarted = KnowledgeCatalog(root)
    with pytest.raises(StaleCatalog):
        restarted.page(project="one", filter="all", cursor=cursor)
    unknown_generation = ("f" * 32 if cursor[:32] != "f" * 32 else "e" * 32) + cursor[32:]
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=unknown_generation)


def test_corruption_unknown_status_and_unreadable_documents_are_attention_never_verified(root):
    seed(root, 3)
    core = KnowledgeLifecycle(root)
    review(core, "guide-0000.md")
    (root / ".flaiwheel/knowledge-reviews/corrupt.json").write_text("{")
    (root / "guide-0001.md").write_text("---\nstatus: unknown\n---\n# Unknown\n")
    (root / "guide-0002.md").write_bytes(b"invalid utf8\xff")
    result = KnowledgeCatalog(root).page(project="one")
    assert result["total"] == 3
    assert all(item["verification"] == "needs_review" for item in result["items"])
    assert all(item["warning_count"] for item in result["items"])
    assert result["counts"]["verified"] == 0


def test_symlinks_private_paths_and_non_regular_files_are_not_followed(root):
    seed(root, 1)
    (root / "link.md").symlink_to(root / "guide-0000.md")
    (root / "nested").symlink_to(root, target_is_directory=True)
    (root / ".private.md").write_text("# Hidden\n")
    (root / ".git").mkdir()
    (root / ".git/private.md").write_text("# Git\n")
    catalog = KnowledgeCatalog(root)
    assert [item["path"] for item in catalog.page(project="one", filter="all")["items"]] == ["guide-0000.md"]
    with pytest.raises(ValueError):
        KnowledgeCatalog(root / "nested")
    (root / ".flaiwheel").symlink_to(root, target_is_directory=True)
    result = catalog.page(project="one")
    assert result["total"] == 1 and result["counts"]["verified"] == 0


@pytest.mark.parametrize("marker_kind", ["directory", "worktree_file"])
def test_nested_repository_scope_and_marker_changes_invalidate_warm_catalog(root, marker_kind):
    seed(root, 30)
    ordinary = root / "guides"
    ordinary.mkdir()
    (ordinary / "ordinary.md").write_text("# Ordinary guide\n")
    nested = ordinary / "other-project"
    nested.mkdir()
    (nested / "private.md").write_text("# Other project knowledge\n")
    marker = nested / ".git"
    root_marker = root / ".git"
    if marker_kind == "directory":
        root_marker.mkdir()
    else:
        root_marker.write_text("gitdir: parent-worktree\n")
    catalog = KnowledgeCatalog(root)
    first = catalog.page(project="one", filter="all")
    assert first["counts"]["all"] == 32  # The root Git marker never hides this project's docs.
    if marker_kind == "directory":
        marker.mkdir()
    else:
        marker.write_text("gitdir: another-worktree\n")
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=first["next_cursor"])
    with patch.object(catalog.core, "_document", wraps=catalog.core._document) as document:
        scoped = catalog.page(project="one", filter="all")
    assert scoped["counts"]["all"] == 31
    ordinary_result = catalog.page(project="one", filter="all", q="Ordinary guide")
    assert [item["path"] for item in ordinary_result["items"]] == ["guides/ordinary.md"]
    assert all(call.args[0] != "guides/other-project/private.md" for call in document.call_args_list)
    assert catalog.page(project="one", filter="all", q="Other project knowledge")["total"] == 0
    # Marker metadata belongs to the manifest even while its subtree is excluded.
    if marker_kind == "directory":
        (marker / "HEAD").write_text("ref: refs/heads/main\n")
    else:
        marker.write_text("gitdir: changed-worktree-reference\n")
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=scoped["next_cursor"])
    scoped = catalog.page(project="one", filter="all")
    if marker_kind == "directory":
        shutil.rmtree(marker)
    else:
        marker.unlink()
    with pytest.raises(StaleCatalog):
        catalog.page(project="one", filter="all", cursor=scoped["next_cursor"])
    restored = catalog.page(project="one", filter="all", q="Other project knowledge")
    assert restored["counts"]["all"] == 32
    assert [item["path"] for item in restored["items"]] == ["guides/other-project/private.md"]


def test_metadata_manifest_bounded_and_build_race_never_publishes(root, monkeypatch):
    seed(root, 5)
    with pytest.raises(ValueError):
        KnowledgeCatalog(root, max_entries=3).page(project="one")
    catalog = KnowledgeCatalog(root)
    document = catalog.core._document
    def race(path, **kwargs):
        result = document(path, **kwargs)
        if path == "guide-0004.md":
            (root / "guide-0000.md").write_text("# Concurrent write\n")
        return result
    monkeypatch.setattr(catalog.core, "_document", race)
    with pytest.raises(StaleCatalog):
        catalog.page(project="one")
    assert catalog._snapshot is None


def test_review_due_boundary_rebuilds_without_file_changes(root):
    seed(root, 1)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    core = KnowledgeLifecycle(root, clock=lambda: now)
    review(core, "guide-0000.md", review_due_at=(now + timedelta(seconds=1)).isoformat())
    catalog = KnowledgeCatalog(root, clock=lambda: now)
    assert catalog.page(project="one")["total"] == 0
    now += timedelta(seconds=2)
    assert catalog.page(project="one")["total"] == 1
