"""Parse the provided policy PDFs into policy-index JSON (C5-01).

Called by service.py at startup and by the ingest endpoint. The index keeps
loading JSON, so hot-swap and validation (index.py) do not depend on
the PDF library. This module is the only place that needs `pypdf`.

Base documents (return policy, warranty, care guides) start with a header:
    doc_id / version / effective_from / effective_to (or "open") / selected_by
followed by clauses. A clause starts with its ID (RP-v2-WIN-FASH-FP, WT-01,
CG-FASH-01) at the start of a line; following lines continue it until the
next clause ID or a section heading. Dates and scope come from the file and
the clause ID, never typed in by hand.

Sale overlays are key/value tables (Overlay ID, Applies to categories,
Orders placed from/to, Return window (days), Precedence...). Values are
passed through as found, so an invalid file is rejected by the index
validator, not silently fixed here. "(missing)" and "(not set)" mean absent.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from pypdf import PdfReader

DOC_TYPES = {"RETURN_POLICY": "return_policy", "WARRANTY_TERMS": "warranty"}
CATEGORY_CODES = {"FASH": "Fashion", "FOOT": "Footwear", "ELEC": "Electronics",
                  "HOME": "Home", "BEAU": "Beauty", "BEA": "Beauty"}
SELLER_CODES = {"FP": "first_party", "MP": "marketplace"}

# Section headings in the return policy. Lines that match one exactly start a
# new section; they must never be glued onto the end of the previous clause.
HEADINGS = {"General", "Return windows by category and seller", "Region",
            "Defective, damaged or wrong items", "Condition",
            "Resolution and refund", "Repeat returns"}

_HEADER = re.compile(r"^(doc_id|version|effective_from|effective_to|"
                     r"selected_by):\s*(.+)$")
_CLAUSE = re.compile(r"^((?:RP-v\d+|WT|CG-[A-Z]+)-[A-Z0-9-]*[A-Z0-9])\s+(.+)$")
_RP_ID = re.compile(r"^RP-(v\d+)-([A-Z]+)-([A-Z0-9]+)(?:-([A-Z]{2}))?$")

OVERLAY_FIELDS = {"Overlay ID": "overlay_id", "Name": "name",
                  "Applies to categories": "categories",
                  "Orders placed from": "from", "Orders placed to": "to",
                  "Return window (days)": "return_window_days",
                  "Reason required": "reason_required",
                  "Precedence": "precedence", "Note": "note"}
_ABSENT = {"(missing)", "(not set)", ""}


def pdf_lines(path: Path) -> list[str]:
    text = "\n".join(page.extract_text() or "" for page in
                     PdfReader(str(path)).pages)
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


# ---- base documents ---------------------------------------------------------
def _scope(clause_id: str, doc_type: str) -> dict:
    """Category, seller type and topic encoded in the clause ID."""
    scope: dict = {}
    m = _RP_ID.match(clause_id)
    if m:
        _, kind, part, seller = m.groups()
        if kind == "WIN":
            scope["topic"] = "return_window"
            scope["category"] = CATEGORY_CODES[part]
            scope["seller_type"] = SELLER_CODES[seller]
        elif kind in CATEGORY_CODES:          # e.g. RP-v2-BEA-01
            scope["category"] = CATEGORY_CODES[kind]
            scope["topic"] = "condition"
        else:
            scope["topic"] = {"DEF": "defect", "CON": "condition",
                              "REG": "region", "REF": "refund",
                              "SER": "repeat_returns",
                              "GEN": "general"}.get(kind, kind.lower())
    elif doc_type == "care_guide":
        code = clause_id.split("-")[1]
        scope["category"] = CATEGORY_CODES[code]
        scope["topic"] = "care"
    elif doc_type == "warranty":
        scope["topic"] = "warranty"
    return scope


def parse_base_document(path: Path, source_name: Optional[str] = None
                        ) -> list[dict]:
    lines = pdf_lines(path)
    header: dict[str, str] = {}
    body_start = 0
    for i, ln in enumerate(lines):
        m = _HEADER.match(ln)
        if not m:
            body_start = i
            break
        header[m.group(1)] = m.group(2).strip()
    for key in ("doc_id", "version", "effective_from", "effective_to"):
        if key not in header:
            raise ValueError(f"{path.name}: header has no {key}")
    if header.get("selected_by", "order_date") != "order_date":
        raise ValueError(f"{path.name}: selected_by is "
                         f"{header['selected_by']!r}, expected order_date")

    raw_id = header["doc_id"]
    doc_type = DOC_TYPES.get(raw_id, "care_guide" if raw_id.startswith("CG-")
                             else None)
    if doc_type is None:
        raise ValueError(f"{path.name}: unknown doc_id {raw_id!r}")
    version = header["version"]
    to = None if header["effective_to"].lower() == "open" else \
        header["effective_to"]

    body = lines[body_start:]
    # Care guides have no section headings; their title is the line before
    # "Synthetic care guide.", and the warranty is one section.
    section = {"care_guide": body[0] if body else "Care guide",
               "warranty": "Warranty terms"}.get(doc_type, "")

    clauses: list[dict] = []
    seen: set[str] = set()
    current: Optional[dict] = None
    for ln in body:
        if ln in HEADINGS:
            section, current = ln, None
            continue
        m = _CLAUSE.match(ln)
        # A line that starts with an ID already defined is a cross-reference
        # wrapped onto a new line ("... unless\nRP-v1-DEF-01 applies."), not a
        # new clause.
        if m and m.group(1) not in seen:
            cid = m.group(1)
            seen.add(cid)
            current = {"clause_id": cid, "section_title": section,
                       "text": m.group(2)}
            clauses.append(current)
        elif current is not None:
            current["text"] += " " + ln
        # Lines before the first clause (title, synthetic notice) are skipped.

    src = source_name or path.name
    chunks = []
    for c in clauses:
        chunk = {"chunk_id": f"{doc_type}:{version}:{c['clause_id']}:0",
                 "doc_id": doc_type, "doc_type": doc_type,
                 "version": version, "effective_from":
                 header["effective_from"], "effective_to": to,
                 "clause_id": c["clause_id"],
                 "section_title": c["section_title"], "source_file": src,
                 "text": c["text"]}
        chunk.update(_scope(c["clause_id"], doc_type))
        chunks.append(chunk)
    if not chunks:
        raise ValueError(f"{path.name}: no clauses found")
    return chunks


# ---- sale overlays -----------------------------------------------------------
def _as_int(value: str):
    try:
        return int(value)
    except ValueError:
        return value            # left as-is so the validator reports it


def parse_overlay(path: Path, source_name: Optional[str] = None
                  ) -> list[dict]:
    """One chunk per category the overlay applies to (same clause_id)."""
    lines = pdf_lines(path)
    try:
        start = lines.index("Details") + 1
    except ValueError:
        raise ValueError(f"{path.name}: no Details table") from None
    labels = sorted(OVERLAY_FIELDS, key=len, reverse=True)
    fields: dict[str, str] = {}
    shown: list[str] = []         # verbatim lines, used as the clause text
    key = None
    for ln in lines[start:]:
        if ln.startswith("Validation result"):
            break                 # never trust the PDF's own verdict
        label = next((lb for lb in labels if ln == lb or
                      ln.startswith(lb + " ")), None)
        if label:
            key = OVERLAY_FIELDS[label]
            fields[key] = ln[len(label):].strip()
            if key != "note":
                shown.append(ln)
        elif key:
            fields[key] += " " + ln
            if key != "note":
                shown[-1] += " " + ln

    fields = {k: v.strip() for k, v in fields.items()}
    oid = fields.get("overlay_id", "")
    if not oid:
        raise ValueError(f"{path.name}: no Overlay ID")
    base = {"doc_id": "sale_overlay", "doc_type": "sale_overlay",
            "version": oid, "clause_id": f"OV-{oid}",
            "section_title": fields.get("name", oid),
            "source_file": source_name or path.name, "sale_event": oid,
            "topic": "return_window",
            "effective_from": fields.get("from"),
            "effective_to": fields.get("to") or None,
            "text": " ".join(shown)}
    for k in ("return_window_days", "precedence"):
        v = fields.get(k, "").strip()
        if v not in _ABSENT:
            base[k] = _as_int(v)
    reason = fields.get("reason_required", "").strip()
    if reason not in _ABSENT:
        base["reason_required"] = reason.lower() == "true"

    cats = [c.strip() for c in fields.get("categories", "").split(",")
            if c.strip()] or ["*"]
    return [dict(base, category=c,
                 chunk_id=f"sale_overlay:{oid}:OV-{oid}:{c.lower()}")
            for c in cats]


def parse_pdf(path: Path, source_name: Optional[str] = None) -> list[dict]:
    first = pdf_lines(path)[:1]
    if first and first[0].startswith("Sale overlay"):
        return parse_overlay(path, source_name)
    return parse_base_document(path, source_name)
