"""Regression audit for enhanced SRT output (stdlib only)."""

from __future__ import annotations

import re

from .srt_io import Cue, SrtDocument

ERROR_SIGNALS: list[tuple[str, str]] = [
    (r"jointt", "joint 多加 t（原 jointt→jointtt 类误伤产物）"),
    (r"Photoshopphere", "ps→Photoshop 子串误伤产物"),
    (r"whatEVr", "eve→EV 子串误伤产物（whatever→whatEVr）"),
    (r"Fl[uU]x", "flex→lux 子串误伤产物"),
    (r"\b[eE]v[eE][rR]\b", "EV 残留（复核）"),
]

CHAIN_RE = re.compile(r"(?<![A-Za-z0-9.])[A-Za-z0-9]+(?:\.[A-Za-z0-9]+)+(?![A-Za-z0-9])", re.IGNORECASE)


def build_word_inside_signals(mapping_keys: list[str] | set[str]) -> list[tuple[str, str]]:
    signals: list[tuple[str, str]] = []
    skip = {"ps", "width"}
    seen = set()
    for asr in mapping_keys:
        if not isinstance(asr, str) or any(ch in asr for ch in " /."):
            continue
        s = asr.lower()
        if not re.fullmatch(r"[a-z0-9]{3,5}", s):
            continue
        if s in skip or s in seen:
            continue
        seen.add(s)
        pat = (
            r"[A-Za-z0-9_]" + re.escape(asr) + r"[A-Za-z0-9_]*"
            r"|[A-Za-z0-9_]*" + re.escape(asr) + r"[A-Za-z0-9_]"
        )
        signals.append((pat, f"asr 词条 {asr} 词内出现（复核词边界是否漏替换）"))
    return signals


def audit_signals(texts: list[str], signals: list[tuple[str, str]], verdict: str) -> list[dict]:
    hits = []
    for pos, text in enumerate(texts, 1):
        for pat, desc in signals:
            if re.search(pat, text):
                hits.append({"position": pos, "verdict": verdict, "desc": desc, "text": text})
    return hits


def audit_dot_chains(raw_texts: list[str], out_texts: list[str]) -> list[dict]:
    out_chains = [m.group(0) for t in out_texts for m in CHAIN_RE.finditer(t)]
    out_lower_set = {c.lower() for c in out_chains}
    out_seg_tokens = {seg.lower() for c in out_lower_set for seg in c.split(".")}
    results: list[dict] = []
    for pos, t in enumerate(raw_texts, 1):
        for m in CHAIN_RE.finditer(t):
            raw_chain = m.group(0)
            if raw_chain.lower() in out_lower_set:
                continue
            segs = raw_chain.split(".")
            if any(s.lower() not in out_seg_tokens for s in segs):
                has_same_len = any(len(c.split(".")) == len(segs) for c in out_lower_set)
                results.append({
                    "position": pos,
                    "chain": raw_chain,
                    "verdict": "WARN" if has_same_len else "ERROR",
                    "desc": (
                        "点链段被术语替换（复核是否合理）"
                        if has_same_len
                        else "raw 点链结构在 enhanced 中断裂（点可能丢失）"
                    ),
                })
    return results


def check_structure(raw_cues: list[Cue], out_cues: list[Cue]) -> list[dict]:
    errors: list[dict] = []
    if len(raw_cues) != len(out_cues):
        errors.append({
            "verdict": "ERROR",
            "code": "CUE_COUNT_CHANGED",
            "desc": f"cue count changed: {len(raw_cues)} -> {len(out_cues)}",
        })
        return errors
    for pos, (raw, out) in enumerate(zip(raw_cues, out_cues), 1):
        if raw.number_raw != out.number_raw:
            errors.append({
                "position": pos, "verdict": "ERROR", "code": "NUMBER_CHANGED",
                "desc": f"cue number changed: {raw.number_raw!r} -> {out.number_raw!r}",
            })
        if raw.timing_raw != out.timing_raw or raw.start_ms != out.start_ms or raw.end_ms != out.end_ms:
            errors.append({
                "position": pos, "verdict": "ERROR", "code": "TIMING_CHANGED",
                "desc": f"cue timing changed: {raw.timing_raw!r} -> {out.timing_raw!r}",
            })
    return errors


def run_audit(
    out_doc: SrtDocument,
    raw_doc: SrtDocument | None = None,
    mapping_keys: list[str] | set[str] | None = None,
    structure_doc: SrtDocument | None = None,
) -> dict:
    out_texts = [cue.text for cue in out_doc.cues]
    raw_texts = [cue.text for cue in raw_doc.cues] if raw_doc else []
    structure_doc = structure_doc or raw_doc
    errors: list[dict] = []
    warnings: list[dict] = []
    if structure_doc is not None:
        structure = check_structure(structure_doc.cues, out_doc.cues)
        for hit in structure:
            if hit["verdict"] == "ERROR":
                errors.append(hit)
        # map positions to cue numbers for readability
        for hit in structure:
            if "position" in hit and 1 <= hit["position"] <= len(structure_doc.cues):
                hit["cue"] = structure_doc.cues[hit["position"] - 1].index
    errors.extend(audit_signals(out_texts, ERROR_SIGNALS, "ERROR"))
    if mapping_keys:
        warnings.extend(audit_signals(out_texts, build_word_inside_signals(list(mapping_keys)), "WARN"))
    dot = audit_dot_chains(raw_texts, out_texts) if raw_doc else []
    for hit in dot:
        if "position" in hit and raw_doc and 1 <= hit["position"] <= len(raw_doc.cues):
            hit["cue"] = raw_doc.cues[hit["position"] - 1].index
        if hit["verdict"] == "ERROR":
            errors.append(hit)
        else:
            warnings.append(hit)
    for hit in errors + warnings:
        if "position" in hit and not out_doc.cues:
            continue
    return {
        "status": "error" if errors else "ok",
        "errors": errors,
        "warnings": warnings,
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "dot_chains": len(dot),
            "dot_chain_errors": sum(1 for d in dot if d["verdict"] == "ERROR"),
        },
    }
