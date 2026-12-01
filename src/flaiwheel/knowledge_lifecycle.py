"""Local, Git-trackable knowledge lifecycle; no runtime integrations.

Contract: instantiate KnowledgeLifecycle once per project's docs root. inspect/list
return metadata only (never document bodies); eligible is an optional search-time
filter, not an assertion of truth. Markdown/frontmatter remains authoritative base
metadata. Immutable JSON events under .flaiwheel/knowledge-reviews overlay it.
Git commit/push and authorization belong to the caller, not this module.

Only review accepts AuthenticatedHuman, which MUST be supplied by a trusted server
authentication boundary, never constructed from MCP/AI arguments. This value is an
integration contract, not an authentication implementation. propose_review cannot
confirm or invalidate knowledge. Decisions: verify, needs_review, outdated (with a
replacement -> superseded, otherwise deprecated). Age only signals review_due.

Revisions hash UTF-8 content with CRLF/CR normalized to LF, including frontmatter;
no whitespace/BOM stripping. Editing expires verification but NEVER clears a human
invalidation. Only a deliberate verify of the current revision can reactivate it.
Events form a causal DAG: merged concurrent reviews are conflicts, not timestamp
last-writer-wins. Corruption degrades verification and current-search eligibility.
This is a trusted local Git store, not a tamper-proof signature/audit service.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

from .frontmatter import parse, VALID_STATUS


class RevisionConflict(ValueError):
    """The document changed since it was presented for human review."""


@dataclass(frozen=True)
class AuthenticatedHuman:
    principal: str

    def __post_init__(self):
        if not isinstance(self.principal, str) or not self.principal.strip():
            raise ValueError("An authenticated human principal is required")
        _safe_text(self.principal)


def _safe_text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Nonempty text required")
    if re.search(r"-----BEGIN [^-]*(?:PRIVATE KEY|OPENSSH|PGP PRIVATE)", value):
        raise ValueError("Private key material is not knowledge metadata")
    return value


def _time(value):
    if not isinstance(value, str):
        raise ValueError("Timestamp must be an ISO string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class ReviewSnapshot:
    """One event-store read, grouped once for a disposable project catalog."""

    by_path: dict
    ancestors: dict
    warnings: tuple


class KnowledgeLifecycle:
    """Stdlib-only catalog. Paths are root-relative Markdown, without symlinks.

    list_documents and eligible default to current (active) knowledge; pass
    current_only=False for historical discovery. verified_only is opt-in.
    Reasons, proposals, review_due and warnings must be surfaced by integrations.
    Owners and review_due_at are optional review-event metadata (ISO timestamps).
    """

    def __init__(self, docs_root, *, clock=None):
        root = Path(docs_root).absolute()
        if root.is_symlink():
            raise ValueError("Docs root must not be a symlink")
        # Canonicalize trusted root aliases (e.g. macOS /var -> /private/var).
        self.root = root.resolve()
        if not self.root.is_dir():
            raise ValueError("Docs root must exist")
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def _path(self, path):
        p = Path(path)
        if p.is_absolute() or not p.parts or any(x in {"..", ".flaiwheel", ".git"} for x in p.parts):
            raise ValueError("Expected a root-relative document path")
        if p.suffix.lower() != ".md" or any(x.startswith(".") for x in p.parts):
            raise ValueError("Private or non-Markdown path")
        return p.as_posix()

    @contextmanager
    def _directory(self, parts=(), *, create=False):
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, mode=0o700, dir_fd=fd)
                    except FileExistsError:
                        pass
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd
        finally:
            os.close(fd)

    def _document(self, path, *, include_content=False):
        rel = self._path(path)
        p = Path(rel)
        with self._directory(p.parts[:-1]) as directory:
            fd = os.open(p.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "r", encoding="utf-8") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("Document must be a regular file")
                content = stream.read()
        _safe_text(content)
        revision = hashlib.sha256(content.encode("utf-8")).hexdigest()
        result = (rel, revision, parse(content))
        return (*result, content) if include_content else result

    def read_document(self, path):
        """Return inspect metadata plus normalized ``content`` for human review.

        Content is read through the same confined, no-symlink descriptor path.
        A second revision check binds inspection to that content snapshot; callers
        must still submit ``revision`` as expected_revision when reviewing it.
        """
        rel, revision, _, content = self._document(path, include_content=True)
        state = self.inspect_document(rel)
        if state["revision"] != revision:
            raise RevisionConflict("Document changed while loading review detail")
        return {**state, "content": content}

    @contextmanager
    def _store(self, *, write=False):
        with self._directory((".flaiwheel", "knowledge-reviews"), create=write) as fd:
            if write:
                fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield fd
            finally:
                if write:
                    fcntl.flock(fd, fcntl.LOCK_UN)

    def _validate_event(self, event, filename):
        if not isinstance(event, dict) or event.get("schema") != 1:
            raise ValueError("Unknown event schema")
        if not re.fullmatch(r"[0-9a-f]{32}", event["id"]) or filename != event["id"] + ".json":
            raise ValueError("Invalid event ID")
        self._path(event["path"])
        if not re.fullmatch(r"[0-9a-f]{64}", event["revision"]):
            raise ValueError("Invalid revision")
        _time(event["at"])
        _safe_text(event["reason"])
        parents = event["parents"]
        if not isinstance(parents, list) or any(not isinstance(p, str) or not re.fullmatch(r"[0-9a-f]{32}", p) for p in parents):
            raise ValueError("Invalid event parents")
        if event["kind"] == "proposal":
            _safe_text(event["evidence"])
        elif event["kind"] == "review":
            _safe_text(event["actor"])
            if event["decision"] not in {"verify", "needs_review", "outdated"}:
                raise ValueError("Invalid decision")
            replacement = event.get("replacement")
            if replacement is not None:
                self._path(replacement)
                if event["decision"] != "outdated" or replacement == event["path"]:
                    raise ValueError("Invalid replacement")
            if event.get("owner") is not None:
                _safe_text(event["owner"])
            if event.get("review_due_at") is not None:
                _time(event["review_due_at"])
        else:
            raise ValueError("Invalid event kind")
        return event

    def _events(self, fd):
        events, warnings = {}, []
        for name in sorted(os.listdir(fd)):
            if not name.endswith(".json"):
                continue
            try:
                raw = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(raw, "r", encoding="utf-8") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        raise ValueError("Event must be a regular file")
                    event = self._validate_event(json.load(stream), name)
                events[event["id"]] = event
            except (OSError, ValueError, KeyError, TypeError):
                warnings.append(f"Unreadable or invalid review event: {name}")
        ordered, ancestors = [], {}
        pending = dict(events)
        while pending:
            ready = sorted(k for k, e in pending.items() if all(p in ancestors for p in e["parents"]))
            if not ready:
                warnings.append("Missing or cyclic review event ancestry")
                break
            for key in ready:
                event = pending.pop(key)
                if any(events[p]["path"] != event["path"] for p in event["parents"]):
                    warnings.append(f"Cross-document ancestry: {key}")
                    continue
                ancestors[key] = set(event["parents"])
                for parent in event["parents"]:
                    ancestors[key].update(ancestors[parent])
                ordered.append(event)
        return ordered, ancestors, warnings

    def _read_events(self):
        try:
            with self._store() as fd:
                return self._events(fd)
        except FileNotFoundError:
            return [], {}, []

    def history(self, path):
        """Return immutable-event copies, across revisions, plus store warnings."""
        rel = self._path(path)
        events, _, warnings = self._read_events()
        return {"events": [e for e in events if e["path"] == rel], "warnings": warnings}

    def review_snapshot(self):
        """Load and validate events once; safe to reuse only within one build."""
        events, ancestors, warnings = self._read_events()
        by_path = {}
        for event in events:
            by_path.setdefault(event["path"], []).append(event)
        return ReviewSnapshot(by_path, ancestors, tuple(warnings))

    def inspect_document(self, path, *, review_snapshot=None):
        rel, revision, metadata = self._document(path)
        return self.reduce_document(rel, revision, metadata, review_snapshot or self.review_snapshot())

    def reduce_document(self, rel, revision, metadata, snapshot):
        """The shared lifecycle reducer; no filesystem reads or cached authority."""
        events = snapshot.by_path.get(rel, [])
        ancestors, warnings = snapshot.ancestors, list(snapshot.warnings)
        lifecycle = metadata.get("status", "active")
        if not isinstance(lifecycle, str) or lifecycle not in VALID_STATUS:
            lifecycle = "deprecated"
            warnings.append("Invalid frontmatter lifecycle status")
        verification, replacement = "unverified", None
        owner = due = None
        reasons = []
        reviews = [e for e in events if e["kind"] == "review"]
        tips = [e for e in reviews if not any(e["id"] in ancestors[r["id"]] for r in reviews)]
        conflict = len(tips) > 1
        # A causal verify deliberately resolves an invalidation; later edits only
        # expire its confirmation, not resurrect an already resolved invalidation.
        invalidations = [e for e in reviews if e["decision"] == "outdated" and not any(
            r["decision"] == "verify" and e["id"] in ancestors[r["id"]] for r in reviews)]
        if invalidations:
            lifecycle = "deprecated" if any(not e.get("replacement") for e in invalidations) else "superseded"
            replacement = invalidations[-1].get("replacement")
            reasons.extend(e["reason"] for e in invalidations)
        changed_after_verification = any(
            e["decision"] == "verify" and e["revision"] != revision for e in tips)
        if len(tips) == 1:
            latest = tips[0]
            reasons.append(latest["reason"])
            owner, due = latest.get("owner"), latest.get("review_due_at")
            if latest["decision"] == "needs_review":
                verification = "needs_review"
            elif latest["revision"] == revision and latest["decision"] == "verify" and not invalidations:
                lifecycle, verification = "active", "verified"
        proposals = [e for e in events if e["kind"] == "proposal" and not any(
            e["id"] in ancestors[r["id"]] for r in reviews)]
        if proposals or conflict or warnings:
            verification = "needs_review"
        reasons.extend(e["reason"] for e in proposals)
        if conflict:
            warnings.append("Concurrent human reviews require reconciliation")
        review_heads = sorted(e["id"] for e in events if not any(
            e["id"] in ancestors[other["id"]] for other in events))
        return {"path": rel, "revision": revision, "review_heads": review_heads, "metadata": metadata,
                "lifecycle": lifecycle, "verification": verification,
                "replacement": replacement, "owner": owner, "review_due_at": due,
                "review_due": bool(due and _time(due) <= self.clock()),
                "reasons": list(dict.fromkeys(reasons)), "proposals": proposals,
                "changed_after_verification": changed_after_verification,
                "conflict": conflict, "warnings": warnings}

    def eligible(self, document, *, current_only=True, verified_only=False):
        """Filter an inspect result; pending proposals do not invalidate content."""
        return ((not current_only or (document["lifecycle"] == "active" and not document["warnings"]))
                and (not verified_only or document["verification"] == "verified"))

    def list_documents(self, *, current_only=True, verified_only=False):
        result = []
        snapshot = self.review_snapshot()
        for base, directories, files in os.walk(self.root, followlinks=False):
            directories[:] = sorted(d for d in directories if not d.startswith(".") and not (Path(base) / d).is_symlink())
            for name in sorted(files):
                path = (Path(base) / name).relative_to(self.root)
                if path.suffix.lower() != ".md":
                    continue
                try:
                    document = self.inspect_document(path, review_snapshot=snapshot)
                except (ValueError, OSError, UnicodeError):
                    continue
                if self.eligible(document, current_only=current_only, verified_only=verified_only):
                    result.append(document)
        return result

    def _append(self, path, *, expected_revision=None, expected_review_heads=None, **fields):
        with self._store(write=True) as fd:
            rel, revision, _ = self._document(path)
            if expected_revision is not None and revision != expected_revision:
                raise RevisionConflict("Document revision changed; inspect and review again")
            events, ancestors, warnings = self._events(fd)
            if warnings:
                raise ValueError("Resolve corrupt review history before writing")
            document_events = [e for e in events if e["path"] == rel]
            heads = sorted(e["id"] for e in document_events if not any(
                e["id"] in ancestors[other["id"]] for other in document_events))
            if fields.get("kind") == "review":
                if expected_review_heads is None:
                    raise RevisionConflict("Observed review heads required; reload review detail")
                elif expected_review_heads != heads:
                    raise RevisionConflict("Review history changed; reload review detail")
            event = dict(schema=1, id=uuid.uuid4().hex, path=rel, revision=revision,
                         at=self.clock().isoformat(), parents=[e["id"] for e in events if e["path"] == rel], **fields)
            name = event["id"] + ".json"
            self._validate_event(event, name)
            staging = "." + event["id"] + ".pending"
            raw = os.open(staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
            try:
                with os.fdopen(raw, "w", encoding="utf-8") as stream:
                    json.dump(event, stream, sort_keys=True, ensure_ascii=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
                # Hard-link publishes the complete event without overwriting any event.
                os.link(staging, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                os.fsync(fd)
            finally:
                os.unlink(staging, dir_fd=fd)
            return event

    def propose_review(self, path, reason, evidence):
        return self._append(path, kind="proposal", reason=_safe_text(reason), evidence=_safe_text(evidence))

    def review(self, path, expected_revision, decision, actor, reason, replacement=None,
               *, owner=None, review_due_at=None, expected_review_heads=None):
        """Submit the revision AND review_heads observed in the human detail view.

        Heads are required, including an empty list for a new history. The event
        history check runs under the append lock so an unseen invalidation can
        never be cleared merely because the Markdown revision is unchanged.
        """
        if expected_review_heads is not None and (
            not isinstance(expected_review_heads, list)
            or any(not isinstance(head, str) for head in expected_review_heads)
        ):
            raise ValueError("Expected review heads must be a list of event IDs")
        if not isinstance(actor, AuthenticatedHuman):
            raise TypeError("Review requires a server-authenticated human actor")
        if not isinstance(expected_revision, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_revision):
            raise ValueError("Expected revision SHA256 required")
        if replacement is not None:
            replacement, _, _ = self._document(replacement)
        return self._append(path, expected_revision=expected_revision,
                            expected_review_heads=expected_review_heads, kind="review",
                            decision=decision, actor=actor.principal, reason=_safe_text(reason),
                            replacement=replacement, owner=owner, review_due_at=review_due_at)
