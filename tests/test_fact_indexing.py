"""Fact schema quality and real local indexing; no model downloads or services."""
from pathlib import Path

import pytest

from flaiwheel.frontmatter import KNOWN_KEYS, parse, strip_frontmatter
from flaiwheel.indexer import DocsIndexer
from flaiwheel.knowledge_facts import FactStore
from flaiwheel.knowledge_lifecycle import AuthenticatedHuman, KnowledgeLifecycle
from flaiwheel.quality import KnowledgeQualityChecker


class FactEmbedding:
    def __call__(self, input):
        return [[1.0, 0.0, 0.0] for _ in input]

    def name(self):
        return "fact-indexing-test"

    def embed_query(self, input):
        return self(input)


@pytest.fixture
def fact_document(config):
    root = Path(config.docs_path)
    store = FactStore(root)
    fact = store.create_fact(
        fact_id="fact-api-test", subject="s", predicate="p", object="o",
        environment="e", recorded_at="2026-01-01T00:00:00Z",
    )
    path = root / "infrastructure-facts" / f"{fact.id}.md"
    return config, store, path, path.read_text()


def test_small_fact_schema_and_repository_quality(fact_document):
    config, _, path, content = fact_document
    checker = KnowledgeQualityChecker(config)
    rel = str(path.relative_to(config.docs_path))
    assert len(strip_frontmatter(content)) < 200
    assert checker.check_file(path, rel) == []
    assert checker.check_content(content, "infrastructure-fact") == []
    assert not [i for i in checker.check_all()["issues"] if i["file"] == rel]


def test_factstore_json_scalars_and_relations_roundtrip(config):
    store = FactStore(config.docs_path)
    obj = 'https://example.invalid/#fragment, "quoted" café \\ path'
    fact = store.create_fact(subject="service", predicate="uses # endpoint", object=obj,
                             environment="prod", depends_on=("api-1", "service:db"),
                             replaces=("fact-old",), source_path="infra/main.tf",
                             source_revision="abc123")
    path = Path(config.docs_path) / "infrastructure-facts" / f"{fact.id}.md"
    fm = parse(path.read_text())
    assert set(fm) <= KNOWN_KEYS
    assert fm["object"] == obj
    assert fm["predicate"] == "uses # endpoint"
    assert fm["depends_on"] == ["api-1", "service:db"]
    assert fm["replaces"] == ["fact-old"]
    assert parse('---\nobject: "literal # hash" # comment\n---\n')["object"] == "literal # hash"
    assert KnowledgeQualityChecker(config).check_file(path, str(path.relative_to(config.docs_path))) == []
    assert store.list_facts() == [fact]


@pytest.mark.parametrize("old,new,field", [
    ('id: "fact-api-test"', 'id: "bad id"', "id"),
    ('id: "fact-api-test"', 'id: "fact-other"', "id"),
    ('type: "infrastructure-fact"', 'type: "docs"', "type"),
    ('subject: "s"', 'subject: "unstable id"', "subject"),
    ('predicate: "p"', 'predicate: null', "predicate"),
    ('object: "o"', 'object: []', "object"),
    ('environment: "e"', 'environment: ""', "environment"),
    ('status: "active"', 'status: []', "status"),
    ('verification: "unverified"', 'verification: null', "verification"),
    ('recorded_at: "2026-01-01T00:00:00+00:00"', 'recorded_at: null', "recorded_at"),
    ('observed_at: null', 'observed_at: "2026-01-01"', "observed_at"),
    ('valid_from: null', 'valid_from: "not a timestamp"', "valid_from"),
    ('valid_to: null', 'valid_to: "2026-01-01T00:00:00"', "valid_to"),
    ('depends_on: []', 'depends_on: ["bad id"]', "depends_on"),
    ('replaces: []', 'replaces: "fact-old"', "replaces"),
    ('source_path: null', 'source_path: "../private"', "source_path"),
    ('source_revision: null', 'source_revision: []', "source_revision"),
])
def test_malformed_manual_facts_are_critical(fact_document, old, new, field):
    config, _, path, content = fact_document
    assert old in content
    path.write_text(content.replace(old, new))
    checker = KnowledgeQualityChecker(config)
    rel = str(path.relative_to(config.docs_path))
    issues = checker.check_file(path, rel)
    assert any(i["severity"] == "critical" and f"'{field}'" in i["message"] for i in issues)
    assert any(i["severity"] == "critical" and i["file"] == rel for i in checker.check_all()["issues"])


def test_half_open_validity_bounds(fact_document):
    config, _, _, content = fact_document
    checker = KnowledgeQualityChecker(config)
    content = content.replace('valid_from: null', 'valid_from: "2026-01-01T00:00:00Z"')
    equal = content.replace('valid_to: null', 'valid_to: "2026-01-01T01:00:00+01:00"')
    assert any(i["severity"] == "critical" for i in checker.check_content(equal, "infrastructure-fact"))
    later = content.replace('valid_to: null', 'valid_to: "2026-01-02T00:00:00Z"')
    assert checker.check_content(later, "infrastructure-fact") == []


def test_real_fact_index_search_stats_and_lifecycle(fact_document):
    config, store, path, content = fact_document
    config.reranker_enabled = False
    config.hybrid_search = False
    indexer = DocsIndexer(config, embedding_fn=FactEmbedding())
    checker = KnowledgeQualityChecker(config)
    rel = str(path.relative_to(config.docs_path))
    original = store.list_facts()
    result = indexer.index_all(quality_checker=checker)
    assert result["files_quality_skipped"] == 0
    stored = indexer.collection.get(where={"type": "infrastructure-fact"})
    assert stored["ids"]
    assert all(m["source"] == rel and m["type"] == "infrastructure-fact" for m in stored["metadatas"])
    assert indexer.stats["type_distribution"]["infrastructure-fact"] == len(stored["ids"])
    # Existing unchanged assertions may have been indexed before this type existed.
    indexer.collection.update(ids=stored["ids"], metadatas=[{"type": "docs"} for _ in stored["ids"]])
    indexer.index_all(quality_checker=checker)
    assert indexer.collection.get(where={"type": "infrastructure-fact"})["ids"] == stored["ids"]
    hits = indexer.search("Infrastructure fact", type_filter="infrastructure-fact")
    assert hits and all(h["type"] == "infrastructure-fact" and h["source"] == rel for h in hits)
    assert all(h["verification"] == "unverified" and h["current"] for h in hits)
    assert store.list_facts() == original
    assert path.read_text() == content

    lifecycle = KnowledgeLifecycle(config.docs_path)
    snapshot = lifecycle.inspect_document(rel)
    lifecycle.review(rel, expected_revision=snapshot["revision"],
                     expected_review_heads=snapshot["review_heads"], decision="verify",
                     actor=AuthenticatedHuman("fact-test-human"), reason="Checked evidence")
    assert all(h["verification"] == "verified" for h in indexer.search("fact", type_filter="infrastructure-fact"))
    path.write_text(content.replace('verification: "unverified"', 'verification: "verified"'))
    assert indexer.search("fact", type_filter="infrastructure-fact") == []
    indexer.index_all(quality_checker=checker)
    hits = indexer.search("fact", type_filter="infrastructure-fact")
    assert hits and all(h["verification"] == "unverified" for h in hits)
    snapshot = lifecycle.inspect_document(rel)
    lifecycle.review(rel, expected_revision=snapshot["revision"],
                     expected_review_heads=snapshot["review_heads"], decision="outdated",
                     actor=AuthenticatedHuman("fact-test-human"), reason="No longer current")
    assert indexer.search("fact", type_filter="infrastructure-fact") == []
    historical = indexer.search("fact", type_filter="infrastructure-fact", historical=True)
    assert historical and all(not h["current"] for h in historical)

    path.write_text(content.replace('object: "o"', 'object: null'))
    assert indexer.index_all(quality_checker=checker)["files_quality_skipped"] == 1
    assert not indexer.collection.get(where={"type": "infrastructure-fact"})["ids"]
