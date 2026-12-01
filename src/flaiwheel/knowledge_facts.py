"""Project-local, append-only Markdown facts; no extraction, approval or Git side effects.

Bind ``FactStore`` to ONE project's knowledge checkout (the caller authorizes that
root). Records live in infrastructure-facts/ and are ready for normal Git review.
Entity IDs are caller-supplied stable strings, never derived from addresses. Fact
IDs identify assertions, not entities: a correction creates a new ID with replaces.

Times accept aware datetimes or ISO 8601 strings and normalize to UTC. Validity is
[start, end); absent start means UNKNOWN, not recorded_at. An absent end is open.
An as_of query only returns assertions with a known start covering that instant;
it is valid-time lookup, NOT a reconstruction of what was recorded at that time.
Without as_of all assertions are returned, including replaced/unverified records.
Conflicts are review candidates only, opt-in per single-valued predicate; unknown
starts can yield possible overlaps. No operation changes approval or closes time.

Flat YAML frontmatter uses the shared stdlib-only parser, including lossless
JSON-escaped strings. Writers emit JSON values; manual YAML scalars and omitted
optional fields are supported. Optional values default to the Fact dataclass.
Impact follows INBOUND depends_on/replaces edges, including ordinary Markdown
nodes in this checkout only, with depth/node/document bounds and cycle detection.
Filesystem operations use no-follow directory descriptors (POSIX); symlinks fail
closed. The caller must not let an adversary rename the authorized root itself.
"""
from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from .frontmatter import VALID_STATUS, parse


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z")
_FACT_ID = re.compile(r"fact-[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}\Z")


def _entity(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Entity IDs must be stable, nonempty identifier strings")
    return value


def _text(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError("Expected nonempty single-line text")
    return value


def _time(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Times must be timezone-aware ISO 8601 instants")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class Fact:
    id: str
    subject: str
    predicate: str
    object: str
    environment: str
    recorded_at: datetime
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    source_path: str | None = None
    source_revision: str | None = None
    depends_on: tuple[str, ...] = ()
    replaces: tuple[str, ...] = ()
    verification: str = "unverified"


@dataclass(frozen=True)
class ConflictCandidate:
    fact_ids: tuple[str, str]
    subject: str
    predicate: str
    environment: str
    certainty: str  # overlap | possible (unknown start)


@dataclass(frozen=True)
class Impact:
    entity_ids: tuple[str, ...]
    truncated: bool


class FactStore:
    """One authorized checkout; no project switching, network, or auto-commit.

    IDs are rejected rather than lossy-sanitized, preventing filename collisions.
    Invalid records fail loudly; no silently incomplete conflict/impact answers.
    """

    def __init__(self, root: str | Path):
        self.root = Path(os.path.abspath(root))

    def _root_fd(self) -> int:
        fd = os.open(self.root.anchor, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in self.root.parts[1:]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            return fd
        except BaseException:
            os.close(fd)
            raise

    @staticmethod
    def _read(fd: int, name: str) -> str:
        child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            import stat
            if not stat.S_ISREG(os.fstat(child).st_mode):
                raise ValueError("Only regular Markdown files are accepted")
            with os.fdopen(child, encoding="utf-8", closefd=False) as stream:
                return stream.read()
        finally:
            os.close(child)

    def create_fact(
        self, *, subject: str, predicate: str, object: str, environment: str,
        fact_id: str | None = None, recorded_at: datetime | str | None = None,
        observed_at: datetime | str | None = None,
        valid_from: datetime | str | None = None, valid_to: datetime | str | None = None,
        source_path: str | None = None, source_revision: str | None = None,
        depends_on: tuple[str, ...] = (), replaces: tuple[str, ...] = (),
    ) -> Fact:
        """Exclusively create an unverified assertion; never edit earlier records.

        Evidence paths are project-relative references, never opened or resolved
        to fetch evidence; a revision may be supplied independently of the path.
        """
        fact_id = fact_id if fact_id is not None else f"fact-{uuid4().hex}"
        if not isinstance(fact_id, str) or not _FACT_ID.fullmatch(fact_id):
            raise ValueError("Invalid fact ID")
        if source_path is not None:
            _text(source_path)
            if (source_path.startswith(("/", "\\")) or "\\" in source_path
                    or any(p in {"", ".", ".."} for p in source_path.split("/"))
                    or re.match(r"^[A-Za-z]:", source_path)):
                raise ValueError("Evidence path must be project-relative")
        if source_revision is not None:
            _text(source_revision)
        start, end = _time(valid_from), _time(valid_to)
        if start is not None and end is not None and start >= end:
            raise ValueError("valid_to must be later than valid_from")
        fact = Fact(
            fact_id, _entity(subject), _text(predicate), _text(object), _text(environment),
            _time(recorded_at) if recorded_at is not None else datetime.now(timezone.utc),
            _time(observed_at), start, end, source_path, source_revision,
            tuple(_entity(v) for v in depends_on), tuple(_entity(v) for v in replaces),
        )
        data = {"type": "infrastructure-fact", "status": "active", **asdict(fact)}
        lines = ["---"]
        for key, value in data.items():
            if isinstance(value, datetime):
                value = value.isoformat()
            encoded = json.dumps(value, ensure_ascii=True).replace("#", "\\u0023")
            lines.append(f"{key}: {encoded}")
        content = "\n".join(lines) + "\n---\n\n# Infrastructure fact\n\n"
        content += f"{subject} — {predicate} — {object}\n\nEnvironment: {environment}. Verification: unverified.\n"
        root = self._root_fd()
        directory = None
        try:
            try:
                os.mkdir("infrastructure-facts", dir_fd=root)
            except FileExistsError:
                pass
            directory = os.open("infrastructure-facts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
            fd = os.open(f"{fact_id}.md", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            if directory is not None:
                os.close(directory)
            os.close(root)
        return fact

    def list_facts(self, *, as_of: datetime | str | None = None, environment: str | None = None) -> list[Fact]:
        """Read assertions without promoting verification or hiding corrections."""
        instant = _time(as_of)
        root = self._root_fd()
        directory = None
        try:
            try:
                directory = os.open("infrastructure-facts", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
            except FileNotFoundError:
                return []
            facts = []
            for name in sorted(os.listdir(directory)):
                if not name.endswith(".md"):
                    continue
                metadata = parse(self._read(directory, name))
                status = metadata.get("status")
                if (metadata.get("type") != "infrastructure-fact"
                        or not isinstance(status, str) or status not in VALID_STATUS):
                    raise ValueError("Invalid fact type or status")
                required = {"id", "subject", "predicate", "object", "environment", "recorded_at"}
                if not required <= metadata.keys():
                    raise ValueError("Missing required fact fields")
                # Relation/lifecycle metadata may coexist with a fact, but is not
                # part of its assertion payload. Defaults live on Fact itself.
                data = {key: value for key, value in metadata.items() if key in Fact.__dataclass_fields__}
                for key in ("recorded_at", "observed_at", "valid_from", "valid_to"):
                    if key in data:
                        data[key] = _time(data[key])
                for key in ("depends_on", "replaces"):
                    if key in data:
                        if not isinstance(data[key], list):
                            raise ValueError("Fact relations must be lists of stable identifiers")
                        data[key] = tuple(_entity(v) for v in data[key])
                fact = Fact(**data)
                if not isinstance(fact.id, str) or not _FACT_ID.fullmatch(fact.id) or name != f"{fact.id}.md":
                    raise ValueError("Fact ID does not match filename")
                _entity(fact.subject)
                for value in (fact.predicate, fact.object, fact.environment, fact.verification):
                    _text(value)
                if fact.source_path is not None:
                    _text(fact.source_path)
                    if (fact.source_path.startswith(("/", "\\")) or "\\" in fact.source_path
                            or any(p in {"", ".", ".."} for p in fact.source_path.split("/"))
                            or re.match(r"^[A-Za-z]:", fact.source_path)):
                        raise ValueError("Evidence path must be project-relative")
                if fact.source_revision is not None:
                    _text(fact.source_revision)
                if fact.recorded_at is None or (fact.valid_from is not None and fact.valid_to is not None and fact.valid_from >= fact.valid_to):
                    raise ValueError("Invalid fact times")
                if environment is not None and fact.environment != environment:
                    continue
                if instant is not None and (fact.valid_from is None or instant < fact.valid_from or (fact.valid_to is not None and instant >= fact.valid_to)):
                    continue
                facts.append(fact)
            return facts
        finally:
            if directory is not None:
                os.close(directory)
            os.close(root)

    def propose_conflicts(self, *, single_valued_predicates: set[str], environment: str | None = None) -> list[ConflictCandidate]:
        """Read-only pair candidates; endpoint/address cardinality is caller policy."""
        groups: dict[tuple[str, str, str], list[Fact]] = {}
        candidates = []
        for fact in self.list_facts(environment=environment):
            if fact.predicate not in single_valued_predicates:
                continue
            key = (fact.subject, fact.predicate, fact.environment)
            for other in groups.setdefault(key, []):
                if fact.object == other.object:
                    continue
                if ((fact.valid_to is not None and other.valid_from is not None and fact.valid_to <= other.valid_from)
                        or (other.valid_to is not None and fact.valid_from is not None and other.valid_to <= fact.valid_from)):
                    continue
                certainty = "overlap" if fact.valid_from is not None and other.valid_from is not None else "possible"
                candidates.append(ConflictCandidate((other.id, fact.id), *key, certainty))
            groups[key].append(fact)
        return candidates

    def impact(self, entity_id: str, *, max_depth: int = 8, max_nodes: int = 100, max_documents: int = 10000) -> Impact:
        """Return bounded transitive dependents/replacements, excluding the seed.

        A document scan exceeding max_documents raises rather than suggesting a
        complete result. truncated marks reachable nodes omitted by graph bounds.
        Hidden directories (including .git) are not scanned. Symlinks are refused.
        """
        _entity(entity_id)
        if max_depth < 0 or max_nodes < 1 or max_documents < 1:
            raise ValueError("Invalid traversal bounds")
        inbound: dict[str, set[str]] = {}
        seen_ids = set()
        count = 0

        def scan(fd: int) -> None:
            nonlocal count
            with os.scandir(fd) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        raise ValueError("Symlinks are not allowed in the knowledge checkout")
                    if entry.name.startswith("."):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            scan(child)
                        finally:
                            os.close(child)
                    elif entry.name.endswith(".md"):
                        count += 1
                        if count > max_documents:
                            raise ValueError("Document scan limit exceeded")
                        data = parse(self._read(fd, entry.name))
                        node = data.get("id")
                        if not isinstance(node, str):
                            continue
                        _entity(node)
                        if node in seen_ids:
                            raise ValueError("Duplicate entity ID")
                        seen_ids.add(node)
                        for relation in ("depends_on", "replaces"):
                            edges = data.get(relation, [])
                            if not isinstance(edges, list):
                                raise ValueError("Graph edges must be lists")
                            for target in edges:
                                inbound.setdefault(_entity(target), set()).add(node)

        root = self._root_fd()
        try:
            scan(root)
        finally:
            os.close(root)
        queue = deque([(entity_id, 0)])
        visited = {entity_id}
        result = []
        truncated = False
        while queue:
            node, depth = queue.popleft()
            for child in sorted(inbound.get(node, ())):
                if child in visited:
                    continue
                if depth >= max_depth or len(result) >= max_nodes:
                    truncated = True
                    continue
                visited.add(child)
                result.append(child)
                queue.append((child, depth + 1))
        return Impact(tuple(result), truncated)
