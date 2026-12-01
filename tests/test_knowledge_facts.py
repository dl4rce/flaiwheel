"""Standalone facts core contract; no server/indexer or Git mutation required."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from uuid import uuid4

import pytest

from flaiwheel.frontmatter import parse
from flaiwheel.knowledge_facts import FactStore
from flaiwheel.config import Config
from flaiwheel.quality import KnowledgeQualityChecker


@pytest.fixture
def roots():
    root = Path.cwd() / f".facts-test-{uuid4().hex}"
    root.mkdir()
    (root / "a").mkdir()
    (root / "b").mkdir()
    try:
        yield root / "a", root / "b"
    finally:
        shutil.rmtree(root)


@pytest.fixture
def store(roots):
    return FactStore(roots[0])


def create(store, **kwargs):
    return store.create_fact(**{
        "subject": "service-api", "predicate": "address", "object": "192.0.2.1",
        "environment": "production", **kwargs,
    })


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*.md")}


def test_exact_utc_times_evidence_and_unknown_start(store, roots):
    instant = datetime(2026, 1, 2, 3, 4, 5, 123456, timezone(timedelta(hours=2)))
    fact = create(store, recorded_at=instant, observed_at=instant,
                  source_path="setup/deploy.md", source_revision="abc123",
                  object='https://example.test/x#fragment?label="a",b\\c')
    assert fact.verification == "unverified"
    assert fact.valid_from is None
    assert fact.recorded_at == instant.astimezone(timezone.utc)
    assert store.list_facts() == [fact]
    assert store.list_facts(as_of=instant) == []
    content = (roots[0] / "infrastructure-facts" / f"{fact.id}.md").read_text()
    assert parse(content)["id"] == fact.id
    assert parse(content)["status"] == "active"
    assert store.list_facts()[0].object.endswith('label="a",b\\c')


def test_historical_half_open_intervals_not_recording_time(store):
    old = create(store, valid_from="2020-01-01T00:00:00Z", valid_to="2021-01-01T00:00:00Z",
                 recorded_at="2026-01-01T00:00:00Z")
    new = create(store, object="192.0.2.2", valid_from="2021-01-01T00:00:00Z")
    assert store.list_facts(as_of="2020-01-01T01:00:00+01:00") == [old]
    assert store.list_facts(as_of="2021-01-01T00:00:00Z") == [new]
    assert store.propose_conflicts(single_valued_predicates={"address"}) == []


def test_correction_is_separate_and_never_closes_old(store, roots):
    old = create(store, valid_from="2020-01-01T00:00:00Z")
    before = snapshot(roots[0])
    new = create(store, object="192.0.2.2", replaces=(old.id,))
    assert old.id != new.id
    assert new.subject == old.subject
    assert store.list_facts()[0 if old.id < new.id else 1] == old
    assert all(snapshot(roots[0])[p] == value for p, value in before.items())
    assert new.replaces == (old.id,)
    assert store.list_facts(as_of="2024-01-01T00:00:00Z") == [old]


def test_conflicts_historical_scope_unknown_and_read_only(store, roots):
    a = create(store, valid_from="2000-01-01T00:00:00Z", valid_to="2002-01-01T00:00:00Z")
    b = create(store, object="192.0.2.2", valid_from="2001-01-01T00:00:00Z", valid_to="2003-01-01T00:00:00Z")
    create(store, object="192.0.2.3", environment="staging", valid_from="2000-01-01T00:00:00Z")
    create(store, subject="service-other", object="192.0.2.4", valid_from="2000-01-01T00:00:00Z")
    create(store, predicate="endpoint", object="https://example.test")
    before = snapshot(roots[0])
    assert store.propose_conflicts(single_valued_predicates=set()) == []
    candidates = store.propose_conflicts(single_valued_predicates={"address"})
    assert len(candidates) == 1
    assert set(candidates[0].fact_ids) == {a.id, b.id}
    assert candidates[0].certainty == "overlap"
    assert snapshot(roots[0]) == before
    create(store, object="192.0.2.5")
    candidates = store.propose_conflicts(single_valued_predicates={"address"}, environment="production")
    assert sum(c.certainty == "possible" for c in candidates) == 2
    assert store.list_facts(environment="missing") == []


def test_same_objects_do_not_conflict(store):
    create(store)
    create(store)
    assert store.propose_conflicts(single_valued_predicates={"address"}) == []


@pytest.mark.parametrize("field", ["recorded_at", "observed_at", "valid_from", "valid_to"])
@pytest.mark.parametrize("value", ["2026-01-01", "2026-01-01T00:00:00", datetime(2026, 1, 1), "not-a-date"])
def test_reject_naive_and_invalid_times(store, field, value):
    with pytest.raises(ValueError):
        create(store, **{field: value})
    assert store.list_facts() == []


def test_invalid_interval_and_equal_bounds(store):
    for end in ("2020-01-01T00:00:00Z", "2019-01-01T00:00:00Z"):
        with pytest.raises(ValueError):
            create(store, valid_from="2020-01-01T00:00:00Z", valid_to=end)
    with pytest.raises(ValueError):
        store.list_facts(as_of="2026-01-01")


@pytest.mark.parametrize("value", ["../escape", "/absolute", "fact-../bad", "fact-a/b", "fact-a\\b", "", "fact-a\nid: bad"])
def test_malicious_ids(store, value):
    with pytest.raises(ValueError):
        create(store, fact_id=value)
    assert store.list_facts() == []


@pytest.mark.parametrize("value", ["../secret", "/secret", "a/../secret", "a//secret", "C:/secret", "a\\secret", "a\ninjected: true"])
def test_evidence_paths_are_relative_references(store, value):
    with pytest.raises(ValueError):
        create(store, source_path=value)


def test_no_overwrites_or_derived_identity(store):
    a = create(store, fact_id="fact-explicit", subject="stable-node")
    with pytest.raises(FileExistsError):
        create(store, fact_id=a.id, object="192.0.2.2")
    assert store.list_facts() == [a]
    b = create(store, subject=a.subject, object="192.0.2.2")
    assert a.id != b.id and b.subject == a.subject
    with pytest.raises(ValueError):
        create(store, subject="../bad")


def test_symlinks_root_directory_record_and_graph_fail_closed(roots):
    a, b = roots
    alias = a / "linked-root"
    alias.symlink_to(b, target_is_directory=True)
    with pytest.raises(OSError):
        create(FactStore(alias))
    alias.unlink()
    (a / "infrastructure-facts").symlink_to(b, target_is_directory=True)
    with pytest.raises(OSError):
        create(FactStore(a))
    with pytest.raises(OSError):
        FactStore(a).list_facts()
    (a / "infrastructure-facts").unlink()
    store = FactStore(a)
    fact = create(store)
    path = a / "infrastructure-facts" / f"{fact.id}.md"
    saved = b / "outside.md"
    path.rename(saved)
    path.symlink_to(saved)
    with pytest.raises(OSError):
        store.list_facts()
    with pytest.raises(ValueError):
        store.impact("service-api")
    assert saved.exists()


def test_graph_compatibility_cycles_bounds_and_project_isolation(store, roots):
    a, b = roots
    fact = create(store, depends_on=("service-api",))
    doc = a / "architecture"
    doc.mkdir()
    (doc / "service.md").write_text(f"---\nid: service-api\ndepends_on: [client]\n---\n")
    (doc / "client.md").write_text(f"---\nid: client\ndepends_on: [{fact.id}]\n---\n")
    replacement = create(store, replaces=(fact.id,))
    (b / "foreign.md").write_text(f"---\nid: secret\ndepends_on: [{fact.id}]\n---\n")
    result = store.impact("service-api")
    assert set(result.entity_ids) == {fact.id, "client", replacement.id}
    assert not result.truncated
    assert store.impact("service-api", max_depth=0).truncated
    limited = store.impact("service-api", max_nodes=1)
    assert limited.entity_ids == (fact.id,) and limited.truncated
    assert store.impact("missing").entity_ids == ()
    assert FactStore(b).list_facts() == []
    with pytest.raises(ValueError, match="scan limit"):
        store.impact("service-api", max_documents=1)
    for kw in ({"max_depth": -1}, {"max_nodes": 0}, {"max_documents": 0}):
        with pytest.raises(ValueError):
            store.impact("service-api", **kw)


def test_invalid_records_are_not_silently_ignored(store, roots):
    fact = create(store)
    path = roots[0] / "infrastructure-facts" / f"{fact.id}.md"
    path.write_text(path.read_text().replace(fact.id, "fact-other"))
    with pytest.raises(ValueError, match="filename"):
        store.list_facts()
    with pytest.raises(ValueError):
        create(store, object="x\nid: injected")


def test_quality_approved_manual_yaml_defaults_lists_and_conflicts(store, roots):
    directory = roots[0] / "infrastructure-facts"
    directory.mkdir()
    checker = KnowledgeQualityChecker(Config(docs_path=str(roots[0])))
    manual = '''---
type: infrastructure-fact
status: active
id: fact-manual
subject: service-api
predicate: address
object: '192.0.2.9'
environment: production
recorded_at: 2026-01-01T00:00:00Z
---
# Fact

Manual assertion.
'''
    path = directory / "fact-manual.md"
    path.write_text(manual)
    assert checker.check_file(path, "infrastructure-facts/fact-manual.md") == []
    fact = store.list_facts()[0]
    assert fact.verification == "unverified"
    assert fact.observed_at is fact.valid_from is fact.valid_to is None
    assert fact.source_path is fact.source_revision is None
    assert fact.depends_on == fact.replaces == ()
    assert store.list_facts(environment="production") == [fact]
    assert store.list_facts(as_of="2026-01-01T00:00:00Z") == []
    assert store.propose_conflicts(single_valued_predicates={"address"}) == []
    created = create(store, fact_id="fact-created")
    candidates = store.propose_conflicts(single_valued_predicates={"address"})
    assert len(candidates) == 1
    assert set(candidates[0].fact_ids) == {fact.id, created.id}
    assert candidates[0].certainty == "possible"

    extended = manual.replace("id: fact-manual", "id: fact-extended").replace(
        "---\n# Fact", '''depends_on:
  - service-db
  - service:cache
replaces: [fact-manual]
fixes: []
superseded_at: null
source_revision: 'manual-revision'
valid_from: 2025-01-01T00:00:00Z
---
# Fact''')
    extra = directory / "fact-extended.md"
    extra.write_text(extended)
    assert checker.check_file(extra, "infrastructure-facts/fact-extended.md") == []
    parsed = {f.id: f for f in store.list_facts()}["fact-extended"]
    assert parsed.depends_on == ("service-db", "service:cache")
    assert parsed.replaces == ("fact-manual",)
    assert parsed.source_revision == "manual-revision"
    assert store.list_facts(as_of="2026-01-01T00:00:00Z") == [parsed]
    assert path.read_text() == manual and extra.read_text() == extended


@pytest.mark.parametrize("replacement", [
    ('type: "infrastructure-fact"', 'type: docs'),
    ('status: "active"', 'status: unknown'),
    ('recorded_at:', 'missing_recorded_at:'),
    ('depends_on: []', 'depends_on: null'),
    ('replaces: []', 'replaces: service-api'),
    ('verification: "unverified"', 'verification: null'),
    ('source_path: null', 'source_path: ../private'),
    ('source_revision: null', 'source_revision: []'),
])
def test_manual_invalid_records_fail_loudly(store, roots, replacement):
    fact = create(store)
    path = roots[0] / "infrastructure-facts" / f"{fact.id}.md"
    path.write_text(path.read_text().replace(*replacement))
    with pytest.raises(ValueError):
        store.list_facts()
    with pytest.raises(ValueError):
        store.propose_conflicts(single_valued_predicates={"address"})
