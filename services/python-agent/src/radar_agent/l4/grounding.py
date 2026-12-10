"""L2 Attribution Grounding & Hallucination Detector.

Verifies that every concrete price, date, and version number asserted in L2
attribution outputs (title, summary, rd_impact, pm_impact, ops_impact) is
grounded in the raw provenance excerpts, structured diff, or temporal memory.
Any fabricated price, date, or version is flagged as HALLUCINATION_FAIL.
"""
from __future__ import annotations

import json
import re
from typing import Any

_PRICE_RE = re.compile(r"(?:[$¥]\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*元)")
_DATE_RE = re.compile(r"\b(202\d-\d{2}-\d{2})\b")
_VERSION_RE = re.compile(r"\b(v\d+\.\d+(?:\.\d+)?)\b", re.IGNORECASE)


def _extract_prices(text: str) -> set[float]:
    out: set[float] = set()
    for m in _PRICE_RE.finditer(text or ""):
        raw = m.group(1) or m.group(2)
        if raw is not None:
            try:
                out.add(round(float(raw), 6))
            except ValueError:
                pass
    return out


def _extract_all_numbers(text: str) -> set[float]:
    out: set[float] = set()
    for raw in re.findall(r"\d+(?:\.\d+)?", text or ""):
        try:
            out.add(round(float(raw), 6))
        except ValueError:
            pass
    return out


def check_attribution_grounding(
    *,
    generated_texts: list[str],
    evidence_texts: list[str],
    structured_diff: dict[str, Any] | None = None,
) -> dict[str, Any]:
    gen_blob = "\n".join(t for t in generated_texts if t)
    ev_parts = [t for t in evidence_texts if t]
    if structured_diff:
        ev_parts.append(json.dumps(structured_diff, ensure_ascii=False))
    ev_blob = "\n".join(ev_parts)
    ev_blob_l = ev_blob.lower()
    ev_nums = _extract_all_numbers(ev_blob)

    checked_claims: list[dict[str, Any]] = []
    ungrounded_claims: list[dict[str, Any]] = []

    # 1. Verify asserted prices exist in evidence numbers
    for price in sorted(_extract_prices(gen_blob)):
        ok = any(abs(price - n) < 1e-6 for n in ev_nums)
        claim = {"type": "price", "value": price, "grounded": ok}
        checked_claims.append(claim)
        if not ok:
            ungrounded_claims.append(claim)

    # 2. Verify asserted YYYY-MM-DD dates exist in evidence
    for dt in sorted(set(_DATE_RE.findall(gen_blob))):
        ok = dt in ev_blob
        claim = {"type": "date", "value": dt, "grounded": ok}
        checked_claims.append(claim)
        if not ok:
            ungrounded_claims.append(claim)

    # 3. Verify asserted semver versions (vX.Y or vX.Y.Z) exist in evidence
    for ver in sorted({v.lower() for v in _VERSION_RE.findall(gen_blob)}):
        ok = ver in ev_blob_l or ver.lstrip("v") in ev_blob_l
        claim = {"type": "version", "value": ver, "grounded": ok}
        checked_claims.append(claim)
        if not ok:
            ungrounded_claims.append(claim)

    grounded = len(ungrounded_claims) == 0
    return {
        "grounded": grounded,
        "status": "GROUNDED" if grounded else "HALLUCINATION_FAIL",
        "checked_count": len(checked_claims),
        "ungrounded_count": len(ungrounded_claims),
        "checked_claims": checked_claims,
        "ungrounded_claims": ungrounded_claims,
    }


def check_event_grounding(event_dict: dict[str, Any]) -> dict[str, Any]:
    """Convenience wrapper to verify grounding on a serialized CanonicalEvent dict."""
    rd = event_dict.get("rd_impact") or {}
    pm = event_dict.get("pm_impact") or {}
    ops = event_dict.get("ops_impact") or {}
    gen_texts = [
        str(event_dict.get("title") or ""),
        str(event_dict.get("summary") or ""),
        str(rd.get("summary") or ""),
        str(pm.get("summary") or ""),
        str(ops.get("summary") or ""),
    ]
    ev_texts: list[str] = []
    merged_sd: dict[str, Any] = {}
    for p in event_dict.get("provenance") or []:
        ev_texts.append(str(p.get("section_path") or ""))
        ev_texts.append(str(p.get("before_excerpt") or ""))
        ev_texts.append(str(p.get("after_excerpt") or ""))
        if isinstance(p.get("structured_diff"), dict):
            merged_sd.update(p["structured_diff"])
    tc = event_dict.get("temporal_context") or {}
    for pt in tc.get("history_points") or []:
        ev_texts.append(f"{pt.get('date', '')} {pt.get('label', '')} {pt.get('metric_value', '')}")

    return check_attribution_grounding(
        generated_texts=gen_texts,
        evidence_texts=ev_texts,
        structured_diff=merged_sd or None,
    )
