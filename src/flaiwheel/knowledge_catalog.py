"""Disposable, compact project catalog; never an authority for human review.

Cold builds read each Markdown document once and the event store once, using the
same reducer as live inspection. Warm pages only scan a bounded mtime/ctime/size
manifest (including review events); no document/event contents are reread. Child
Git repositories, including worktrees, are excluded; their marker metadata stays
in the manifest. The configured root is always included even with its own .git.
This also detects local writes and Git/reindex file changes without a watcher hook.
A build racing external writes is discarded. Explicit refresh and a five-minute
snapshot lifetime cover metadata-preserving external restores. Cursors expire on
any manifest change, refresh, process restart, or review-due boundary. Clients
must restart at page one on 409. Counts are project-wide, independent of q.

Search matches compact path/title/owner/reason metadata, not full document text.
Only /document and /reviews supply authoritative revisions and review heads.
"""
from __future__ import annotations

import base64
from collections import Counter
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import threading
import time
import uuid

from .frontmatter import strip_frontmatter
from .knowledge_lifecycle import KnowledgeLifecycle, ReviewSnapshot, _time


FILTERS = frozenset({"attention", "all", "unverified", "verified", "needs_review",
                     "overdue", "changed", "conflicts", "warnings", "inactive"})


class InvalidCursor(ValueError):
    """Malformed cursor, or a cursor used with a different query."""


class StaleCatalog(ValueError):
    """The snapshot changed; start at page one and inspect live detail."""


class KnowledgeCatalog:
    def __init__(self, docs_root, *, clock=None, max_entries=100000, lifetime=300):
        self.core = KnowledgeLifecycle(docs_root, clock=clock)
        self.max_entries = max_entries
        self.lifetime = lifetime
        self._secret = secrets.token_bytes(32)
        self._generation = uuid.uuid4().hex
        self._lock = threading.RLock()
        self._snapshot = None

    def _manifest(self):
        """Descriptor-relative stat only. Never traverse a symlink, even in a race."""
        entries, documents = [], []

        def visit(fd, prefix=(), events=False):
            if prefix and not events:
                try:
                    marker = os.stat(".git", dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    # Child repositories are separate scopes. Track the marker
                    # itself so cached pages also expire when its metadata changes.
                    entries.append(("/".join((*prefix, ".git")), marker.st_mtime_ns,
                                    marker.st_ctime_ns, marker.st_size, marker.st_mode,
                                    marker.st_ino, marker.st_dev))
                    if len(entries) > self.max_entries:
                        raise ValueError("Knowledge catalog metadata limit exceeded")
                    return
            with os.scandir(fd) as children:
                for child in children:
                    name = child.name
                    parts = (*prefix, name)
                    if not events and name.startswith("."):
                        if not prefix and name == ".flaiwheel":
                            # Only the review store matters, not unrelated hidden data.
                            try:
                                with self.core._directory((name, "knowledge-reviews")) as store:
                                    visit(store, (name, "knowledge-reviews"), True)
                            except FileNotFoundError:
                                pass
                            except OSError:
                                entries.append(("review-store-unavailable",))
                        continue
                    info = child.stat(follow_symlinks=False)
                    mode = info.st_mode
                    is_directory = stat.S_ISDIR(mode)
                    if events and not name.endswith(".json"):
                        continue
                    if not events and not is_directory and Path(name).suffix.lower() != ".md":
                        continue
                    entries.append(("/".join(parts), info.st_mtime_ns, info.st_ctime_ns,
                                    info.st_size, mode, info.st_ino, info.st_dev))
                    if len(entries) > self.max_entries:
                        raise ValueError("Knowledge catalog metadata limit exceeded")
                    if is_directory and not events:
                        nested = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            visit(nested, parts)
                        finally:
                            os.close(nested)
                    elif stat.S_ISREG(mode) and not events:
                        documents.append("/".join(parts))

        with self.core._directory() as fd:
            visit(fd)
        digest = hashlib.sha256(repr(sorted(entries)).encode()).hexdigest()
        return digest, sorted(documents)

    @staticmethod
    def _compact(state, title):
        attention = []
        if state["conflict"]:
            attention.append("conflicts")
        if state["warnings"]:
            attention.append("warnings")
        if state["verification"] == "needs_review":
            attention.append("needs_review")
        if state["review_due"]:
            attention.append("overdue")
        if state.get("changed_after_verification"):
            attention.append("changed")
        explanations = {
            "conflicts": ("Conflicting human decisions", "Inspect evidence and reconcile the decisions"),
            "warnings": ("Document or review history could not be trusted", "Resolve the warning before reviewing"),
            "needs_review": ("Review requested", "Read the evidence and decide whether this is still correct"),
            "overdue": ("Scheduled review is overdue", "Check the source and set the next review date"),
            "changed": ("Changed since its last human verification", "Review the updated text"),
        }
        if attention:
            reason, action = explanations[attention[0]]
        elif state["lifecycle"] != "active":
            reason, action = "No longer current", "Consult its replacement or historical context"
        elif state["verification"] == "verified":
            reason, action = "Human-reviewed at catalog build", "Open live detail before relying on verification"
        else:
            reason, action = "Not yet human-reviewed (not urgent)", "Review when this knowledge is needed"
        return {
            "path": state["path"], "title": title[:200],
            "lifecycle": state["lifecycle"], "verification": state["verification"],
            "review_due": state["review_due"], "review_due_at": state["review_due_at"],
            "owner": (state["owner"] or "")[:200] or None,
            "attention": attention, "reason": reason, "next_action": action,
            "proposal_count": len(state["proposals"]), "warning_count": len(state["warnings"]),
            "conflict": state["conflict"],
            "changed_after_verification": state.get("changed_after_verification", False),
        }

    def _build(self, manifest, paths):
        try:
            reviews = self.core.review_snapshot()
        except (OSError, ValueError, UnicodeError):
            reviews = ReviewSnapshot({}, {}, ("Review store unavailable",))
        items, due_boundaries = [], []
        for path in paths:
            title = Path(path).stem
            try:
                rel, revision, metadata, content = self.core._document(path, include_content=True)
                state = self.core.reduce_document(rel, revision, metadata, reviews)
                heading = re.search(r"^#\s+(.+)$", strip_frontmatter(content), re.MULTILINE)
                if heading:
                    title = heading.group(1).strip()
            except (OSError, ValueError, UnicodeError):
                state = {"path": path, "lifecycle": "unknown", "verification": "needs_review",
                         "review_due": False, "review_due_at": None, "owner": None,
                         "proposals": [], "conflict": False, "warnings": ["Document unavailable"]}
            if state["review_due_at"] and not state["review_due"]:
                due_boundaries.append(_time(state["review_due_at"]))
            items.append(self._compact(state, title))
        # Never publish a mixed snapshot while files are changing externally.
        if self._manifest()[0] != manifest:
            raise StaleCatalog("Knowledge changed while building catalog")
        counts = Counter({key: 0 for key in FILTERS})
        for item in items:
            for key in FILTERS:
                counts[key] += self._matches(item, key)
        self._snapshot = {"id": uuid.uuid4().hex, "manifest": manifest,
                          "items": items, "counts": dict(counts), "built": time.monotonic(),
                          "due": min(due_boundaries) if due_boundaries else None,
                          "generated_at": self.core.clock().isoformat()}

    @staticmethod
    def _matches(item, filter):
        if filter == "all":
            return True
        if filter == "attention":
            return bool(item["attention"])
        if filter == "inactive":
            return item["lifecycle"] != "active"
        if filter in {"unverified", "verified"}:
            return item["verification"] == filter
        return filter in item["attention"]

    def _encode(self, payload):
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        signed = raw + hmac.new(self._secret, raw, hashlib.sha256).digest()
        return self._generation + "." + base64.urlsafe_b64encode(signed).decode().rstrip("=")

    def _decode(self, cursor):
        try:
            if not isinstance(cursor, str) or not re.fullmatch(r"[0-9a-f]{32}\.[A-Za-z0-9_-]{1,4000}", cursor):
                raise ValueError()
            generation, token = cursor.split(".", 1)
            # A different cache/process generation is untrusted but definitely
            # unusable. Return stale without decoding or accepting its payload.
            if generation != self._generation:
                raise StaleCatalog("Catalog generation expired; restart from page one")
            signed = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            raw, signature = signed[:-32], signed[-32:]
            if not hmac.compare_digest(signature, hmac.new(self._secret, raw, hashlib.sha256).digest()):
                raise ValueError()
            payload = json.loads(raw)
            if not isinstance(payload, dict) or type(payload.get("offset")) is not int or payload["offset"] < 1:
                raise ValueError()
            return payload
        except StaleCatalog:
            raise
        except (ValueError, TypeError, UnicodeError):
            raise InvalidCursor("Invalid catalog cursor") from None

    def page(self, *, project, q="", filter="attention", limit=25, cursor=None, refresh=False):
        if filter not in FILTERS or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid catalog filter or limit")
        q = q.strip().casefold()
        binding = {"project": project, "q": hashlib.sha256(q.encode()).hexdigest(),
                   "filter": filter, "limit": limit}
        payload = self._decode(cursor) if cursor is not None else None
        if payload and (any(payload.get(k) != v for k, v in binding.items()) or refresh):
            raise InvalidCursor("Cursor does not match the catalog query")
        with self._lock:
            manifest, paths = self._manifest()
            snapshot = self._snapshot
            expired = snapshot and (time.monotonic() - snapshot["built"] >= self.lifetime
                                    or (snapshot["due"] and self.core.clock() >= snapshot["due"]))
            changed = not snapshot or snapshot["manifest"] != manifest or expired or refresh
            if payload and (changed or payload.get("snapshot") != snapshot["id"]):
                raise StaleCatalog("Catalog changed; restart from page one")
            if changed:
                self._build(manifest, paths)
            snapshot = self._snapshot
            matches = [item for item in snapshot["items"] if self._matches(item, filter) and
                       (not q or q in " ".join(str(item[k] or "") for k in
                                              ("path", "title", "owner", "reason")).casefold())]
            offset = payload["offset"] if payload else 0
            end = offset + limit
            next_cursor = self._encode({**binding, "snapshot": snapshot["id"], "offset": end}) if end < len(matches) else None
            return {"project": project, "snapshot": snapshot["id"],
                    "generated_at": snapshot["generated_at"], "items": matches[offset:end],
                    "counts": dict(snapshot["counts"]), "total": len(matches),
                    "limit": limit, "next_cursor": next_cursor}
