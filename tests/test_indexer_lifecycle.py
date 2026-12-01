"""Search-time lifecycle contract, using deterministic local embeddings only."""
import hashlib
from pathlib import Path

import pytest

from flaiwheel.indexer import DocsIndexer
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle


class LocalEmbedding:
    def __call__(self, input):
        return [[1.0, 0.0, 0.0] for _ in input]

    def name(self):
        return "lifecycle-test"

    def embed_query(self, input):
        return self(input)


@pytest.fixture
def indexer(config):
    config.reranker_enabled = False
    config.hybrid_search = False
    return DocsIndexer(config, embedding_fn=LocalEmbedding())


def persist(indexer, name="architecture/lifecycle.md", status="active"):
    content = f"---\nstatus: {status}\n---\n# Lifecycle\n\nDocument knowledge lifecycle content for deterministic search testing.\n"
    path = Path(indexer.config.docs_path) / name
    path.write_text(content)
    indexer.index_single(name, content)
    return path, content


def review(indexer, path, decision, **kwargs):
    lifecycle = KnowledgeLifecycle(indexer.config.docs_path)
    rel = str(path.relative_to(indexer.config.docs_path))
    snapshot = lifecycle.inspect_document(rel)
    lifecycle.review(rel, expected_revision=snapshot["revision"],
                     expected_review_heads=snapshot["review_heads"],
                     decision=decision, actor=AuthenticatedHuman("test-human"),
                     reason="Human reviewed this knowledge", **kwargs)


def test_virtual_content_and_legacy_migration_remain_unverified(indexer):
    indexer.index_single("architecture/virtual.md", "# Virtual\n\nUnsaved knowledge content remains available to existing index_single clients.")
    hit = indexer.search("knowledge")[0]
    assert hit["source_state"] == "virtual"
    assert hit["verification"] == "unverified"
    assert hit["document_revision"]
    assert hit["warnings"]
    stored = indexer.collection.get()
    metadata = {k: v for k, v in stored["metadatas"][0].items()
                if k not in {"document_revision", "source_revision", "source_present"}}
    indexer.collection.update(ids=stored["ids"], metadatas=[metadata])
    # Chroma updates merge metadata; replace the record to model a legacy index.
    indexer.collection.delete(ids=stored["ids"])
    indexer.collection.upsert(ids=stored["ids"], documents=stored["documents"], metadatas=[metadata])
    assert indexer.search("knowledge") == []
    legacy = indexer.search("knowledge", historical=True)[0]
    assert legacy["document_revision"] is None
    assert legacy["verification"] == "unverified"
    assert any("Legacy" in w for w in legacy["warnings"])


@pytest.mark.parametrize("status", ["deprecated", "superseded"])
def test_frontmatter_lifecycle_current_and_historical(indexer, status):
    persist(indexer, status=status)
    assert indexer.search("knowledge") == []
    hit = indexer.search("knowledge", historical=True)[0]
    assert hit["lifecycle"] == status
    assert hit["current"] is False
    assert hit["verification"] == "unverified"


def test_reviews_apply_immediately_and_revision_edit_never_verifies_stale_text(indexer):
    path, content = persist(indexer)
    review(indexer, path, "verify")
    assert indexer.search("knowledge")[0]["verification"] == "verified"
    path.write_text(content + "\nNew changed knowledge after review.\n")
    assert indexer.search("knowledge") == []
    historical = indexer.search("knowledge", historical=True)[0]
    assert historical["source_state"] == "stale"
    assert historical["verification"] == "unverified"
    assert historical["current"] is False
    assert historical["document_revision"] != historical["current_revision"]
    indexer.index_single(str(path.relative_to(indexer.config.docs_path)), path.read_text())
    current = indexer.search("knowledge")[0]
    assert current["verification"] == "unverified"
    review(indexer, path, "outdated")
    assert indexer.search("knowledge") == []
    assert indexer.search("knowledge", historical=True)[0]["lifecycle"] == "deprecated"


def test_missing_source_excluded_even_when_safety_retains_index(indexer):
    path, _ = persist(indexer)
    path.unlink()
    assert indexer.search("knowledge") == []
    old = indexer.search("knowledge", historical=True)[0]
    assert old["source_state"] == "missing"
    assert old["current"] is False
    assert old["verification"] == "unverified"


def test_corrupt_review_events_conservative(indexer):
    persist(indexer)
    directory = Path(indexer.config.docs_path) / ".flaiwheel/knowledge-reviews"
    directory.mkdir(parents=True)
    (directory / "broken.json").write_text("not json")
    assert indexer.search("knowledge") == []
    old = indexer.search("knowledge", historical=True)[0]
    assert old["verification"] == "needs_review"
    assert old["warnings"]


def test_filtered_candidates_do_not_hide_lower_valid_hit_before_rerank(indexer, monkeypatch):
    persist(indexer, "architecture/old.md", status="deprecated")
    persist(indexer, "architecture/current.md")
    data = indexer.collection.get()
    hits = [{"id": cid, "metadata": meta, "text": text, "score": 0.01, "_from": "vector"}
            for cid, meta, text in zip(data["ids"], data["metadatas"], data["documents"])]
    hits.sort(key=lambda hit: "old" not in hit["metadata"]["source"])
    fetched = []
    monkeypatch.setattr(indexer, "_vector_search", lambda q, k, f: fetched.append(k) or hits[:k])
    indexer.config.reranker_enabled = True
    monkeypatch.setattr(indexer, "_rerank", lambda q, candidates, k: candidates[:k])
    results = indexer.search("knowledge", top_k=1, type_filter="architecture")
    assert results[0]["source"] == "architecture/current.md"
    assert fetched == [indexer.collection.count()]


def test_non_markdown_uses_raw_source_hash_not_extracted_hash(indexer):
    path = Path(indexer.config.docs_path) / "document.html"
    path.write_text("<html><body><h1>Knowledge</h1><p>Knowledge content in an HTML source document is converted before indexing.</p></body></html>")
    from flaiwheel.readers import extract_text
    content = extract_text(path)
    indexer.index_single(path.name, content)
    data = indexer.collection.get()
    meta = data["metadatas"][0]
    assert meta["document_revision"] == hashlib.sha256(content.encode()).hexdigest()
    assert meta["source_revision"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert meta["document_revision"] != meta["source_revision"]
    assert indexer.search("knowledge")[0]["source_state"] == "present"
    path.write_text(path.read_text().replace("<body>", "<body class='changed'>"))
    assert indexer.search("knowledge") == []
    assert indexer.search("knowledge", historical=True)[0]["source_state"] == "stale"


def test_per_search_source_inspection_memo_and_type_filter(indexer, monkeypatch):
    path, content = persist(indexer)
    indexer.index_single(str(path.relative_to(indexer.config.docs_path)), content + "\n## More\n\nFurther detailed lifecycle knowledge in a second separate chunk for the same source.\n")
    path.write_text(content + "\n## More\n\nFurther detailed lifecycle knowledge in a second separate chunk for the same source.\n")
    original = KnowledgeLifecycle.inspect_document
    calls = []
    def inspect(self, source):
        calls.append(source)
        return original(self, source)
    monkeypatch.setattr(KnowledgeLifecycle, "inspect_document", inspect)
    hits = indexer.search("knowledge", historical=True, type_filter="architecture")
    assert len(hits) >= 2
    assert len(calls) == 1
    assert all(h["type"] == "architecture" for h in hits)
    assert indexer.search("knowledge", historical=True, type_filter="bugfix") == []


def test_canonical_newline_hash_matches_lifecycle(indexer):
    path, content = persist(indexer)
    path.write_bytes(content.replace("\n", "\r\n").encode())
    indexer.index_single(str(path.relative_to(indexer.config.docs_path)), content.replace("\n", "\r\n"))
    review(indexer, path, "verify")
    assert indexer.search("knowledge")[0]["verification"] == "verified"


def test_legacy_revision_cannot_inherit_current_human_verification(indexer):
    path, _ = persist(indexer)
    review(indexer, path, "verify")
    stored = indexer.collection.get()
    metadata = {k: v for k, v in stored["metadatas"][0].items()
                if k not in {"document_revision", "source_revision", "source_present"}}
    indexer.collection.delete(ids=stored["ids"])
    indexer.collection.upsert(ids=stored["ids"], documents=stored["documents"], metadatas=[metadata])
    assert indexer.search("knowledge")[0]["verification"] == "unverified"


def test_virtual_source_materialized_with_different_content_is_stale(indexer):
    indexer.index_single("architecture/virtual.md", "# Virtual\n\nOriginal unsaved knowledge with sufficient detail to create a chunk.")
    (Path(indexer.config.docs_path) / "architecture/virtual.md").write_text(
        "# Virtual\n\nDifferent persisted knowledge must not verify old virtual indexed content.")
    assert indexer.search("knowledge") == []
    assert indexer.search("knowledge", historical=True)[0]["source_state"] == "stale"


def test_hybrid_filters_both_retrievers_before_fusion(indexer, monkeypatch):
    persist(indexer, "architecture/old.md", status="superseded")
    persist(indexer, "bugfix-log/valid.md")
    data = indexer.collection.get()
    hits = [{"id": cid, "metadata": meta, "text": text, "score": 1.0, "_from": "bm25"}
            for cid, meta, text in zip(data["ids"], data["metadatas"], data["documents"])]
    indexer.config.hybrid_search = True
    indexer._bm25_index = object()
    indexer._bm25_corpus_ids = data["ids"]
    monkeypatch.setattr(indexer, "_vector_search", lambda *a: hits)
    monkeypatch.setattr(indexer, "_bm25_search", lambda *a: hits)
    results = indexer.search("knowledge", top_k=1, type_filter="bugfix")
    assert len(results) == 1
    assert results[0]["source"] == "bugfix-log/valid.md"
    assert results[0]["current"] is True


def test_proposal_and_review_due_surface_without_invalidating_active(indexer):
    path, _ = persist(indexer)
    review(indexer, path, "verify", owner="docs-team", review_due_at="2020-01-01T00:00:00+00:00")
    lifecycle = KnowledgeLifecycle(indexer.config.docs_path)
    rel = str(path.relative_to(indexer.config.docs_path))
    lifecycle.propose_review(rel, "Please review this knowledge", "Local tests suggest drift")
    hit = indexer.search("knowledge")[0]
    assert hit["lifecycle"] == "active"
    assert hit["verification"] == "needs_review"
    assert hit["review_due"] is True
    assert hit["owner"] == "docs-team"
    assert hit["proposals"]
    assert "Please review this knowledge" in hit["reasons"]


def test_index_all_attaches_revision_metadata_and_detects_source_edit(indexer):
    path = Path(indexer.config.docs_path) / "architecture/bulk.md"
    path.write_text("# Bulk knowledge\n\nDocument knowledge in a real file used by the full diff-aware indexing path.\n")
    indexer.index_all()
    stored = indexer.collection.get(where={"source": "architecture/bulk.md"})
    assert stored["metadatas"][0]["source_present"] is True
    assert stored["metadatas"][0]["document_revision"] == hashlib.sha256(path.read_bytes()).hexdigest()
    path.unlink()
    assert all(hit["source"] != "architecture/bulk.md" for hit in indexer.search("knowledge", top_k=50))


@pytest.mark.parametrize("source", ["../escape.md", "/outside.md", ".flaiwheel/knowledge-reviews/event.json", ".git/config"])
def test_protected_sources_never_return_even_historical(indexer, source):
    indexer.index_single(source, "# Hidden\n\nProtected source content must never become visible through historical discovery.")
    assert indexer.search("content", historical=True) == []


def test_symlink_directory_sources_never_return_even_historical(indexer):
    root = Path(indexer.config.docs_path)
    (root / "linked").symlink_to(root / "architecture", target_is_directory=True)
    indexer.index_single("linked/content.md", "# Hidden\n\nSymlink directory source content must never bypass project path protections.")
    assert indexer.search("content", historical=True) == []


def test_deleted_legacy_source_requires_historical_search(indexer):
    path, _ = persist(indexer)
    data = indexer.collection.get()
    metadata = [{k: v for k, v in meta.items()
                 if k not in {"document_revision", "source_revision", "source_present"}}
                for meta in data["metadatas"]]
    indexer.collection.delete(ids=data["ids"])
    indexer.collection.upsert(ids=data["ids"], documents=data["documents"], metadatas=metadata)
    path.unlink()
    assert indexer.search("knowledge") == []
    assert indexer.search("knowledge", historical=True)[0]["source_state"] == "missing"


def test_normal_reindex_refreshes_legacy_repeated_chunks_without_reembedding(indexer, monkeypatch):
    source = "architecture/repeated.md"
    path = Path(indexer.config.docs_path) / source
    repeated = "# Repeated knowledge\n\nIdentical knowledge sections must refresh legacy provenance without reembedding.\n\n"
    content = repeated * 3 + "# Distinct knowledge\n\nA distinct section must also receive the refreshed provenance metadata.\n"
    path.write_text(content)
    monkeypatch.setattr("flaiwheel.indexer._iter_docs", lambda root: iter([path]))
    chunks = indexer.chunk_markdown(content, source)
    expected = {chunk["id"]: chunk["metadata"] for chunk in chunks}
    assert len(chunks) > len(expected) > 1
    indexer.index_all()
    stored = indexer.collection.get()
    legacy_metadata = [{k: v for k, v in meta.items()
                        if k not in {"document_revision", "source_revision", "source_present"}}
                       for meta in stored["metadatas"]]
    # Chroma updates merge metadata, so replace records to simulate a legacy index.
    indexer.collection.delete(ids=stored["ids"])
    indexer.collection.upsert(ids=stored["ids"], documents=stored["documents"], metadatas=legacy_metadata)
    original_update = indexer.collection.update
    updates = []
    upserts = []
    embeddings = []

    def update(**kwargs):
        updates.append(kwargs)
        return original_update(**kwargs)

    monkeypatch.setattr(indexer.collection, "update", update)
    monkeypatch.setattr(indexer.collection, "upsert", lambda **kwargs: upserts.append(kwargs))
    monkeypatch.setattr(LocalEmbedding, "__call__", lambda self, input: embeddings.append(input) or [])
    result = indexer.index_all()

    assert result["chunks_upserted"] == 0
    assert upserts == []
    assert embeddings == []
    assert len(updates) == 1
    assert len(updates[0]["ids"]) == len(set(updates[0]["ids"])) == len(expected)
    refreshed = indexer.collection.get()
    assert dict(zip(refreshed["ids"], refreshed["metadatas"])) == expected


def test_normal_reindex_refreshes_raw_provenance_without_reembedding(indexer, monkeypatch):
    path = Path(indexer.config.docs_path) / "document.html"
    path.write_text("<html><body><h1>Knowledge</h1><p>Knowledge content in an HTML source document used for provenance recovery.</p></body></html>")
    monkeypatch.setattr("flaiwheel.indexer._iter_docs", lambda root: iter([path]))
    indexer.index_all()
    path.write_text(path.read_text().replace("<body>", "<body class='changed'>"))
    assert all(hit["source"] != "document.html" for hit in indexer.search("knowledge", top_k=50))
    original = indexer.collection.upsert
    calls = []
    monkeypatch.setattr(indexer.collection, "upsert", lambda **kwargs: calls.append(kwargs) or original(**kwargs))
    result = indexer.index_all()
    assert result["chunks_upserted"] == 0
    assert calls == []
    assert indexer.search("knowledge")[0]["source_state"] == "present"
