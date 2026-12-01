"""Hot-swappable policy index (C5-02, C5-04).

Policies live as JSON files under one directory, searched recursively. Base
versions and sale overlays are just files there, e.g. `overlays/sale_x.json`.
Publishing a new version or a sale overlay means dropping in a file and
calling `reload()` (or `reload_if_changed()` from a poller). No redeploy.

Each JSON file holds a list of chunk objects with the PolicyChunk fields.
Dates are ISO strings (`"2026-11-26"`), and `effective_to` may be null.

Reload safety:
- A new snapshot is built and validated in full before it is swapped in:
  per-chunk schema checks, duplicate chunk_ids and base-version overlaps
  (`find_version_overlaps`, gap G3).
- If validation fails, the old snapshot stays live and the errors are
  returned. This is the "bad document" handled failure for the demo.
- The swap replaces one reference under a lock. A reader that already took
  `index.snapshot` keeps a consistent view for its whole request.
- `snapshot_id` is a content hash, so the audit trail can record exactly
  which policy set produced an answer.
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

from app.features.c5_policy.schema import (ANY, KNOWN_CATEGORIES, RETURN_WINDOW,
                                   DocType, PolicyChunk, find_version_overlaps,
                                   select_applicable)
from app.features.c5_policy.retrieval import Ranker, RetrievalHit, retrieve

_REQUIRED = ("chunk_id", "doc_id", "doc_type", "version", "effective_from",
             "clause_id", "section_title", "text")


class PolicyLoadError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def validate_overlay(d: dict) -> list[str]:
    """Rules a sale overlay must pass before it can go live. Checked on the
    raw file, before any default is filled in, so a missing field is caught
    (the provided BAD example tests all four)."""
    errors = []
    if "precedence" not in d:
        errors.append("missing field: precedence")
    elif not isinstance(d["precedence"], int) or isinstance(
            d["precedence"], bool):
        errors.append("precedence must be an integer")
    cat = str(d.get("category", ANY)).lower()
    if cat == ANY or cat not in KNOWN_CATEGORIES:
        errors.append(f"category must be a known category, got "
                      f"{d.get('category')!r} (known: "
                      f"{', '.join(sorted(KNOWN_CATEGORIES))})")
    w = d.get("return_window_days")
    if not isinstance(w, int) or isinstance(w, bool) or not 1 <= w <= 90:
        errors.append(f"return_window_days must be an integer between 1 "
                      f"and 90, got {w!r}")
    if not d.get("effective_to"):
        errors.append("sale_overlay must have an end date")
    try:
        start = date.fromisoformat(d["effective_from"])
        end = d.get("effective_to")
        if end and date.fromisoformat(end) < start:
            errors.append("effective_to (orders placed to) is before "
                          "effective_from (orders placed from)")
    except (KeyError, TypeError, ValueError) as e:
        errors.append(f"bad overlay dates: {e}")
    return errors


def chunk_from_dict(d: dict, source_file: str) -> PolicyChunk:
    missing = [k for k in _REQUIRED if k not in d]
    if missing:
        raise ValueError(f"{d.get('chunk_id', '?')}: missing {missing}")
    doc_type = DocType(d["doc_type"])
    errors = validate_overlay(d) if doc_type == DocType.SALE_OVERLAY else []
    if errors:  # report every problem, not just the first
        raise ValueError(f"{d['chunk_id']}: " + "; ".join(errors))
    to = d.get("effective_to")
    return PolicyChunk(
        chunk_id=d["chunk_id"], doc_id=d["doc_id"], doc_type=doc_type,
        version=d["version"],
        effective_from=date.fromisoformat(d["effective_from"]),
        effective_to=date.fromisoformat(to) if to else None,
        clause_id=d["clause_id"], section_title=d["section_title"],
        source_file=d.get("source_file", source_file), text=d["text"],
        category=d.get("category", ANY), region=d.get("region", ANY),
        seller_type=d.get("seller_type", ANY),
        sale_event=d.get("sale_event"),
        precedence=d.get("precedence", 0),
        topic=d.get("topic", RETURN_WINDOW
                    if doc_type == DocType.SALE_OVERLAY else ""),
        return_window_days=d.get("return_window_days"))


@dataclass(frozen=True)
class IndexSnapshot:
    snapshot_id: str
    loaded_at: datetime
    chunks: tuple[PolicyChunk, ...]
    files: tuple[str, ...]

    def retrieve(self, query: str, order_date: date, category: str,
                 region: str, seller_type: str, k: int = 3,
                 ranker: Optional[Ranker] = None) -> list[RetrievalHit]:
        return retrieve(self.chunks, query, order_date, category, region,
                        seller_type, k=k, ranker=ranker)

    def clause(self, clause_id: str, order_date: date, category: str,
               region: str, seller_type: str) -> Optional[RetrievalHit]:
        """Fetch the clause the rules engine cited (its rule_id), but only if
        it is in force for this order. None means the rules engine and the
        policy set disagree: flag it and route to a human."""
        for c in select_applicable(self.chunks, order_date, category, region,
                                   seller_type):
            if c.clause_id == clause_id:
                return RetrievalHit(c, 1.0)
        return None


@dataclass(frozen=True)
class ReloadResult:
    ok: bool
    snapshot_id: str            # id now live (old one if the reload failed)
    chunk_count: int
    errors: list[str] = field(default_factory=list)
    swapped: bool = False


def _policy_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*.json") if p.is_file())


def build_snapshot(root: Path) -> IndexSnapshot:
    """Parse and validate every policy file. Raises PolicyLoadError."""
    errors: list[str] = []
    chunks: list[PolicyChunk] = []
    digest = hashlib.sha256()
    files = _policy_files(root)
    if not files:
        errors.append(f"no policy files under {root}")
    for path in files:
        rel = path.relative_to(root).as_posix()
        raw = path.read_bytes()
        digest.update(rel.encode() + b"\0" + raw + b"\0")
        try:
            items = json.loads(raw)
            if not isinstance(items, list):
                raise ValueError("top level must be a list of chunks")
        except ValueError as e:
            errors.append(f"{rel}: {e}")
            continue
        for item in items:
            try:
                chunks.append(chunk_from_dict(item, rel))
            except (ValueError, TypeError, AttributeError) as e:
                errors.append(f"{rel}: {e}")

    seen: dict[str, int] = {}
    for c in chunks:
        seen[c.chunk_id] = seen.get(c.chunk_id, 0) + 1
    errors += [f"duplicate chunk_id {cid}" for cid, n in seen.items() if n > 1]
    errors += find_version_overlaps(chunks)
    if errors:
        raise PolicyLoadError(errors)
    return IndexSnapshot(snapshot_id=digest.hexdigest()[:12],
                         loaded_at=datetime.now(timezone.utc),
                         chunks=tuple(chunks),
                         files=tuple(p.relative_to(root).as_posix()
                                     for p in files))


class PolicyIndex:
    """Holds the live snapshot and swaps it on reload."""

    def __init__(self, policy_dir: str | Path):
        self.root = Path(policy_dir)
        self._lock = threading.Lock()
        self._fingerprint: Optional[tuple] = None
        self._fingerprint = self._current_fingerprint()
        # Fail fast at startup: an agent must not start with no policy.
        self._snapshot = build_snapshot(self.root)

    @property
    def snapshot(self) -> IndexSnapshot:
        return self._snapshot

    def retrieve(self, *args, **kwargs) -> list[RetrievalHit]:
        return self._snapshot.retrieve(*args, **kwargs)

    def reload(self) -> ReloadResult:
        with self._lock:
            self._fingerprint = self._current_fingerprint()
            try:
                new = build_snapshot(self.root)
            except PolicyLoadError as e:
                old = self._snapshot
                return ReloadResult(False, old.snapshot_id, len(old.chunks),
                                    e.errors)
            swapped = new.snapshot_id != self._snapshot.snapshot_id
            self._snapshot = new
            return ReloadResult(True, new.snapshot_id, len(new.chunks),
                                swapped=swapped)

    def reload_if_changed(self) -> Optional[ReloadResult]:
        """Cheap poll: reload only if files were added, removed or edited.
        A rejected file is not retried until it changes again."""
        if self._current_fingerprint() == self._fingerprint:
            return None
        return self.reload()

    def _current_fingerprint(self) -> tuple:
        return tuple((p.as_posix(), p.stat().st_mtime_ns, p.stat().st_size)
                     for p in _policy_files(self.root))
