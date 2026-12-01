"""Read-only bugfix federation and revision-guarded learning configuration.

Contract: construct one BugfixSharing(registry, policy_path) per instance. Trusted
administration code calls save_policy(enabled=..., source_opt_ins=[...],
destinations={destination: [source, ...]}). Project checklists use save_learning
to merge one destination and optionally its independent source permission. This
is configuration, NOT an authorization boundary: HTTP adapters must authorize
policy updates. Search accepts only a destination, never a caller-provided source
list. local_only can narrow access but cannot broaden it. No session/project
binding is changed.

Version 1 global pauses remain unchanged until an explicit checklist save. That
save migrates to version 2 per-destination pauses, preserving unrelated paused
grants without resuming them. Version 2 enabled is derived from active grants;
legacy full-policy writes preserve individual pauses and can still pause all.

Policy snapshots expose a canonical content revision. External policy writers
must pass expected_revision to avoid silently restoring revoked grants. Comparison
and persistence are serialized within this instance;
use a single instance for all threads (multi-process writers need external
coordination). JSON replacement is atomic and failed writes retain the old
snapshot. Invalid persisted policy disables sharing with a warning, not local
search. top_k must be an integer from 1 through MAX_TOP_K.

Registry identities currently are names, not durable immutable IDs. Integration
MUST call prune_project(name) before removing a project, and abort removal if
pruning fails, so name reuse cannot inherit grants. Runtime validation excludes
missing projects but cannot detect deletion/recreation between observations.
Durable project IDs should replace names before independent registry mutation
or multi-process administration is supported.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .project import ProjectRegistry

MAX_TOP_K = 50
_RRF_K = 60
_POLICY_WARNING = "Bugfix sharing policy is invalid or unreadable; sharing is disabled."


@dataclass(frozen=True)
class SharingPolicy:
    enabled: bool = False
    source_opt_ins: tuple[str, ...] = ()
    destinations: tuple[tuple[str, tuple[str, ...]], ...] = ()
    version: int = 1
    paused_destinations: tuple[str, ...] = ()

    @property
    def revision(self) -> str:
        """Opaque content revision, including per-destination pauses in version 2."""
        canonical = json.dumps(_serialize(self), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PolicyConflict(RuntimeError):
    """The caller's policy snapshot no longer matches the current policy."""


@dataclass(frozen=True)
class SourceError:
    source_project: str
    message: str = "Bugfix search failed."


@dataclass(frozen=True)
class SearchResult:
    results: tuple[dict, ...]
    errors: tuple[SourceError, ...] = ()
    warnings: tuple[str, ...] = ()


class LocalSearchError(RuntimeError):
    """Local search failed; no shared context was searched as a fallback."""

    def __init__(self, source_project: str):
        self.source_project = source_project
        super().__init__(f"Local bugfix search failed for project {source_project}.")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate policy key")
        result[key] = value
    return result


def _names(value, known: set[str]) -> tuple[str, ...]:
    if not isinstance(value, list) or any(
        not isinstance(name, str) or name not in known for name in value
    ):
        raise ValueError("Policy projects must be registered names in a list")
    if len(set(value)) != len(value):
        raise ValueError("Duplicate policy project")
    return tuple(sorted(value))


def _validate(data, known: set[str]) -> SharingPolicy:
    if not isinstance(data, dict) or type(data.get("version")) is not int:
        raise ValueError("Invalid sharing policy schema")
    version = data["version"]
    if version not in (1, 2):
        raise ValueError("Unsupported sharing policy version")
    fields = {"version", "enabled", "source_opt_ins", "destinations"}
    if version == 2:
        fields.add("paused_destinations")
    if set(data) != fields:
        raise ValueError("Invalid sharing policy schema")
    if type(data["enabled"]) is not bool or not isinstance(data["destinations"], dict):
        raise ValueError("Invalid sharing policy values")
    sources = _names(data["source_opt_ins"], known)
    grants = []
    for destination, values in data["destinations"].items():
        if destination not in known:
            raise ValueError("Unknown destination project")
        allowed = _names(values, known)
        if destination in allowed or not set(allowed).issubset(sources):
            raise ValueError("Grants require source opt-in and must not include self")
        grants.append((destination, allowed))
    paused = _names(data["paused_destinations"], known) if version == 2 else ()
    if not set(paused).issubset(data["destinations"]):
        raise ValueError("Only configured destinations can be paused")
    if version == 2 and data["enabled"] != any(values and name not in paused for name, values in grants):
        raise ValueError("Version 2 enabled must reflect active destination grants")
    return SharingPolicy(data["enabled"], sources, tuple(sorted(grants)), version, paused)


def _serialize(policy: SharingPolicy) -> dict:
    data = {
        "version": policy.version,
        "enabled": policy.enabled,
        "source_opt_ins": list(policy.source_opt_ins),
        "destinations": {name: list(sources) for name, sources in policy.destinations},
    }
    if policy.version == 2:
        data["paused_destinations"] = list(policy.paused_destinations)
    return data


class BugfixSharing:
    """Instance policy store and federator using only registry.all/indexer.search."""

    def __init__(self, registry: ProjectRegistry, policy_path: Path | str):
        self._registry = registry
        self._path = Path(policy_path)
        self._lock = threading.RLock()
        self._policy = SharingPolicy()
        self._warning: str | None = None
        self.reload_policy()

    def _contexts(self) -> dict:
        return {context.name: context for context in self._registry.all()}

    def snapshot(self) -> SharingPolicy:
        with self._lock:
            return self._policy

    def reload_policy(self) -> SharingPolicy:
        """Explicitly reload external changes; errors fail closed until saved/reloaded."""
        with self._lock:
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"),
                                  object_pairs_hook=_unique_object)
                policy = _validate(data, set(self._contexts()))
                warning = None
            except FileNotFoundError:
                policy, warning = SharingPolicy(), None
            except (OSError, ValueError, TypeError, RecursionError):
                policy, warning = SharingPolicy(), _POLICY_WARNING
            self._policy, self._warning = policy, warning
            return policy

    def save_policy(self, *, enabled: bool, source_opt_ins: list[str],
                    destinations: dict[str, list[str]],
                    expected_revision: str | None = None) -> SharingPolicy:
        """Atomically compare and replace policy; caller must authorize the admin.

        HTTP callers must supply the loaded revision. Omission is reserved for
        trusted internal administration, not unversioned client requests.
        """
        with self._lock:
            if expected_revision is not None and expected_revision != self._policy.revision:
                raise PolicyConflict("Sharing policy changed; reload before saving")
            data = {"version": 1, "enabled": enabled,
                    "source_opt_ins": source_opt_ins, "destinations": destinations}
            if self._policy.version == 2:
                _validate(data, set(self._contexts()))
                # Legacy full-policy writers must not accidentally resume migrated pauses.
                paused = (set(self._policy.paused_destinations) & destinations.keys()
                          if enabled else set(destinations))
                data.update(version=2, paused_destinations=sorted(paused),
                            enabled=any(values and name not in paused
                                        for name, values in destinations.items()))
            policy = _validate(data, set(self._contexts()))
            self._persist(policy)
            return policy

    def save_learning(self, destination: str, *, read_from: list[str],
                      expected_revision: str, allow_as_source: bool | None = None) -> SharingPolicy:
        """Merge one destination without granting authority over other sources.

        Version 1 globally paused grants become individually paused in version 2.
        Only saving a destination's explicit checklist resumes that destination;
        unrelated paused grants are retained, never silently reactivated.
        """
        with self._lock:
            old = self._policy
            if expected_revision != old.revision:
                raise PolicyConflict("Sharing policy changed; reload before saving")
            known = set(self._contexts())
            if destination not in known:
                raise ValueError("Unknown destination project")
            selected = _names(read_from, known)
            if destination in selected or not set(selected).issubset(old.source_opt_ins):
                raise ValueError("Selected sources must opt in independently")
            if allow_as_source is not None and type(allow_as_source) is not bool:
                raise ValueError("Source permission must be a boolean")
            sources = set(old.source_opt_ins)
            grants = {name: list(values) for name, values in old.destinations}
            paused = (set(old.paused_destinations) if old.version == 2
                      else set(grants) if not old.enabled else set())
            if allow_as_source is True:
                sources.add(destination)
            elif allow_as_source is False:
                sources.discard(destination)
                grants = {name: [source for source in values if source != destination]
                          for name, values in grants.items()}
            if selected:
                grants[destination] = list(selected)
            else:
                grants.pop(destination, None)
            paused.discard(destination)
            paused.intersection_update(grants)
            policy = _validate({"version": 2,
                                "enabled": any(values and name not in paused
                                               for name, values in grants.items()),
                                "source_opt_ins": sorted(sources), "destinations": grants,
                                "paused_destinations": sorted(paused)}, known)
            self._persist(policy)
            return policy

    def _persist(self, policy: SharingPolicy) -> None:
        # A sibling file keeps replacement on the same filesystem; 0600 by default.
        pending = self._path.with_name(f".{self._path.name}.{uuid.uuid4().hex}.pending")
        try:
            fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(_serialize(policy), stream, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending, self._path)
        finally:
            pending.unlink(missing_ok=True)
        self._policy, self._warning = policy, None

    def prune_project(self, name: str) -> SharingPolicy:
        """Persist removal of inbound/outbound grants BEFORE registry removal.

        Also works after removal, but that ordering cannot prevent name-reuse races.
        """
        with self._lock:
            policy = self._policy
            grants = tuple((dest, tuple(source for source in sources if source != name))
                           for dest, sources in policy.destinations if dest != name)
            paused = tuple(dest for dest in policy.paused_destinations if dest != name)
            pruned = SharingPolicy(
                (any(sources and dest not in paused for dest, sources in grants)
                 if policy.version == 2 else policy.enabled),
                tuple(source for source in policy.source_opt_ins if source != name),
                grants, policy.version, paused,
            )
            self._persist(pruned)
            return pruned

    @staticmethod
    def _search(context, query: str, top_k: int) -> list[dict]:
        hits = context.indexer.search(query, top_k=top_k, type_filter="bugfix")
        # Copy results so provenance never mutates the indexer's own objects.
        if not isinstance(hits, list) or any(not isinstance(hit, dict) for hit in hits):
            raise ValueError("Invalid search results")
        return copy.deepcopy(hits[:top_k])

    def search(self, destination: str, query: str, top_k: int = 5, *,
               local_only: bool = False) -> SearchResult:
        """Search self first, then direct opted-in sources, globally capped by RRF.

        Results preserve relevance for display only. rrf_score determines ordering;
        ties prefer local then lexicographic project order. Provenance is attached
        as source_project and sharing ('local'/'shared'). Errors never include
        underlying exception text. Local failure raises LocalSearchError instead
        of returning a potentially misleading shared-only answer.
        """
        if type(top_k) is not int or not 1 <= top_k <= MAX_TOP_K:
            raise ValueError(f"top_k must be an integer from 1 to {MAX_TOP_K}")
        if type(local_only) is not bool:
            raise ValueError("local_only must be a boolean")
        with self._lock:
            policy, warning = self._policy, self._warning
            # Capture identities with the grants: pruning must not interleave
            # between the policy snapshot and registry lookup on name reuse.
            contexts = self._contexts()
        if not isinstance(destination, str) or destination not in contexts:
            raise ValueError("Unknown destination project")
        try:
            local = self._search(contexts[destination], query, top_k)
        except Exception:
            raise LocalSearchError(destination) from None
        sources = []
        if policy.enabled and destination not in policy.paused_destinations and not local_only:
            sources = [name for name in dict(policy.destinations).get(destination, ())
                       if name != destination and name in policy.source_opt_ins
                       and name in contexts]
        batches = [(destination, local)]
        errors = []
        for name in sources:
            try:
                batches.append((name, self._search(contexts[name], query, top_k)))
            except Exception:
                errors.append(SourceError(name))
        ranked = []
        for name, hits in batches:
            seen = set()
            rank = 0
            for hit in hits:
                # Missing/invalid coordinates are not proof of duplicate identity.
                source, start, end = (hit.get("source"), hit.get("line_start"),
                                      hit.get("line_end"))
                if (isinstance(source, str) and source and type(start) is int
                        and type(end) is int and 0 < start <= end):
                    key = (name, source, start, end)
                    if key in seen:
                        continue
                    seen.add(key)
                rank += 1
                hit.update(source_project=name,
                           sharing="local" if name == destination else "shared",
                           rrf_score=1 / (_RRF_K + rank))
                ranked.append(hit)
        ranked.sort(key=lambda hit: -hit["rrf_score"])
        return SearchResult(tuple(ranked[:top_k]), tuple(errors),
                            (warning,) if warning else ())
