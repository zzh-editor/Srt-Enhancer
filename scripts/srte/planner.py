"""Plan construction and approval-based application."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .audit import run_audit
from .config import DEFAULT_CONFIG
from .matching import contains_term
from .packs import (PACK_IDS, apply_glossary, keyword_matches, load_all_packs, merge_packs,
                    score_packs, suggest_packs)
from .pipeline import (CONFIDENCE_TABLE, RULE_ALLOWED_KEYS, PipelineContext, apply_ai_edits,
                       build_changes, build_entries, confidence_label, is_auto_key, run_pipeline)
from .segmentation import build_segmented_cues
from .srt_io import Cue, OutputExistsError, SrtDocument, SrtError, atomic_write_text, format_srt, parse_srt_text, read_srt


def _override_mapping(value, flag: str) -> dict:
    if value is None:
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise SrtError("INVALID_ARGS", f"{flag} must be valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise SrtError("INVALID_ARGS", f"{flag} must be a JSON object of from->to strings")
    result = {}
    for key, to in value.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(to, str) or not to.strip():
            raise SrtError("INVALID_ARGS", f"{flag} keys and values must be non-empty strings")
        result[key] = {"to": to, "note": ""}
    return result


def _validate_ai_edits(data) -> list[dict]:
    if data is None:
        return []
    if isinstance(data, dict):
        if set(data) != {"edits"} or not isinstance(data["edits"], list):
            raise SrtError("INVALID_AI_EDITS", "ai edits object must be {'edits': [...]}")
        data = data["edits"]
    if not isinstance(data, list):
        raise SrtError("INVALID_AI_EDITS", "ai edits must be a JSON array")
    return data


def _cue_dict(cue: Cue) -> dict:
    return {"position": 0, "number_raw": cue.number_raw, "timing_raw": cue.timing_raw,
            "start_ms": cue.start_ms, "end_ms": cue.end_ms, "lines": list(cue.lines)}


def _cues_from_base(plan: dict) -> list[Cue]:
    cues = []
    for i, item in enumerate(plan.get("segmentation", {}).get("base_cues", []), 1):
        cues.append(Cue(i, str(item["number_raw"]), item["timing_raw"], int(item["start_ms"]),
                        int(item["end_ms"]), list(item["lines"]), 0))
    return cues


def _scan_contextual(results, bundle) -> list[dict]:
    items = []
    for result in results:
        for key in sorted(bundle.contextual, key=len, reverse=True):
            alts = bundle.contextual[key]
            if alts and contains_term(result.final, key):
                items.append({"cue": result.cue.index, "position": result.position, "term": key,
                              "candidates": [{"to": a["to"], "note": a.get("note", ""), "pack": a.get("pack", "")} for a in alts],
                              "advice": "仅按上下文确认是否为误识；确认后用 --ai-edits 提交，不要自动替换"})
    return items


def _scan_title_aliases(results, bundle) -> list[dict]:
    items = []
    aliases = getattr(bundle, "title_aliases", {}) or {}
    if not aliases:
        return items
    titles = sorted(getattr(bundle, "titles", {}) or {}, key=len, reverse=True)
    for result in results:
        cleaned = re.sub(r"《[^《》]*》", " ", result.final)
        for title in titles:
            if title in cleaned:
                cleaned = cleaned.replace(title, " ")
        for alias, official in sorted(aliases.items(), key=lambda kv: -len(kv[0])):
            hit = contains_term(cleaned, alias) if alias.isascii() else alias in cleaned
            if hit:
                items.append({
                    "type": "title_candidate",
                    "cue": result.cue.index,
                    "position": result.position,
                    "alias": alias,
                    "official_title": official,
                    "advice": "简称/非官方写法需联网核实官方名；确认后用 --ai-edits type title_mark 提交，不要直接给简称加书名号",
                })
    return items


def _scan_missing_gloss(results, bundle) -> list[dict]:
    terms = set()
    for meta in bundle.corrections.values():
        if meta.get("to"):
            terms.add(meta["to"])
    for value in bundle.casing.values():
        terms.add(value)
    for item in bundle.known_correct:
        terms.add(item)
    for values in bundle.contextual.values():
        for alt in values:
            terms.add(alt["to"])
    missing = []
    seen = set()
    for result in results:
        for term in sorted(terms, key=len, reverse=True):
            if not term or term in bundle.glosses:
                continue
            if not contains_term(result.final, term):
                continue
            token = (result.position, term)
            if token in seen:
                continue
            seen.add(token)
            missing.append({"type": "missing_gloss", "cue": result.cue.index, "position": result.position,
                            "term": term, "advice": "确认中文释义后写入个人术语库或内置包，再重跑 plan"})
    return missing


def build_plan(
    input_path: str,
    *,
    config: dict,
    config_exists: bool = False,
    storage_report: dict | None = None,
    glossary: dict | None = None,
    selected_packs: list[str] | None = None,
    overrides: object = None,
    web_overrides: object = None,
    ai_edits: object = None,
    output_path: str | None = None,
    words_path: str | None = None,
    segmentation: object = None,
    preference_sources: dict | None = None,
) -> dict:
    input_abs = str(Path(input_path).resolve())
    doc = read_srt(input_path)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(config)
    glossary = glossary or {"schema": "srte-glossary/v1", "terms": {}, "glosses": {}, "casing": {}, "rejected": []}
    all_packs = load_all_packs()
    texts = [c.text for c in doc.cues]
    scores = score_packs(texts, all_packs)
    matches = keyword_matches(texts, all_packs)
    suggested = suggest_packs(scores)
    if selected_packs is None:
        chosen_domains = []
        source = "default_general"
    else:
        for pid in selected_packs:
            if pid not in PACK_IDS:
                raise SrtError("INVALID_ARGS", f"unknown data pack: {pid}")
        chosen_domains = []
        for pid in selected_packs:
            if pid != "general" and pid not in chosen_domains:
                chosen_domains.append(pid)
        source = "explicit"
    disagreement = None
    if source == "explicit" and set(suggested) != set(chosen_domains):
        disagreement = {"chosen_packs": chosen_domains, "suggested_packs": suggested,
                        "pack_scores": scores, "matched_keywords": matches, "source": source,
                        "note": "引擎关键词打分与显式选包不一致；已记录，不改变本次加载，需改包时重新 plan"}
    elif source == "default_general" and suggested:
        disagreement = {"chosen_packs": [], "suggested_packs": suggested,
                        "pack_scores": scores, "matched_keywords": matches, "source": source,
                        "note": "未显式传 --packs，仅加载 general；领域包建议见 suggested_packs，需显式 --packs 重新 plan"}
    selected = ["general"] + chosen_domains
    bundle = merge_packs(selected, all_packs)
    apply_glossary(bundle, glossary)
    user_ov = _override_mapping(overrides, "--overrides")
    web_ov = _override_mapping(web_overrides, "--web-overrides")
    entries = build_entries(bundle, user_ov, web_ov, glossary.get("terms", {}))

    base_cues = doc.cues
    seg_meta = None
    resolved_words = None
    if segmentation is not None:
        if words_path:
            resolved_words = str(Path(words_path).resolve())
        else:
            auto_words = Path(input_abs).with_suffix(".words.json")
            if auto_words.exists():
                resolved_words = str(auto_words)
        base_cues, seg_meta = build_segmented_cues(doc.cues, segmentation, resolved_words)
        seg_meta["approved_input"] = True
        seg_meta["words_path"] = resolved_words
        seg_meta["base_cues"] = []
        for i, c in enumerate(base_cues):
            item = _cue_dict(c); item["position"] = i + 1; seg_meta["base_cues"].append(item)

    ctx = PipelineContext(
        bundle=bundle, entries=entries, casing_overrides=dict(glossary.get("casing", {})),
        config=cfg, match_mode=cfg.get("match_mode", "auto"),
        mixed_typesetting=bool(cfg.get("mixed_typesetting", True)),
        title_marking=bool(cfg.get("title_marking", True)),
        terminology_annotation=bool(cfg.get("terminology_annotation", False)),
    )
    results = run_pipeline(base_cues, ctx)
    apply_ai_edits(results, _validate_ai_edits(ai_edits), ctx.terminology_annotation)
    changes = build_changes(results)
    contextual = _scan_contextual(results, bundle)
    title_candidates = _scan_title_aliases(results, bundle)
    missing_gloss = _scan_missing_gloss(results, bundle) if ctx.terminology_annotation else []

    base_doc = SrtDocument(cues=base_cues)
    final_doc = SrtDocument(cues=[r.cue.with_text(r.final) for r in results])
    audit = run_audit(final_doc, raw_doc=doc, mapping_keys=[e["asr"] for e in entries], structure_doc=base_doc)

    if output_path:
        out_abs = str(Path(output_path).resolve())
    else:
        inp = Path(input_abs)
        out_abs = str(inp.with_name(inp.stem + "_Enhancer.srt"))
    if os.path.normcase(out_abs) == os.path.normcase(input_abs):
        raise SrtError("INVALID_ARGS", "output path must differ from input path")

    decisions = []
    if disagreement:
        decisions.append({"id": "pack_selection", "type": "pack_selection", "detail": disagreement})
    for conflict in bundle.conflicts:
        decisions.append({"id": f"pack_conflict:{conflict['type']}:{conflict['key']}", "type": "pack_conflict", "detail": conflict})
    for item in title_candidates:
        decisions.append({"id": f"title_candidate:{item['position']}:{item['alias']}", **item})
    for item in missing_gloss:
        decisions.append({"id": f"missing_gloss:{item['position']}:{item['term']}", **item})
    sources = preference_sources or {k: ("config" if config_exists else "default") for k in ("mixed_typesetting", "title_marking", "terminology_annotation")}
    auto_ids = [c["id"] for c in changes if c["auto"]]
    pending_ids = [c["id"] for c in changes if not c["auto"]]
    report = {
        "packs": selected, "selected_domain_packs": chosen_domains, "pack_source": source,
        "pack_scores": scores, "matched_keywords": matches, "suggested_packs": suggested,
        "pack_disagreement": disagreement, "pack_conflicts": bundle.conflicts,
        "config_saved": config_exists, "needs_first_run": not config_exists,
        "import_hint": None if config_exists else "无已存配置：可先导入 srte-export.json，或在首次使用时完成偏好设置",
        "preferences": {"mixed_typesetting": cfg["mixed_typesetting"], "terminology_annotation": cfg["terminology_annotation"],
                        "title_marking": cfg["title_marking"], "sources": sources},
        "storage": storage_report or {},
        "overrides_not_found_in_input": sorted(k for k in {**user_ov, **web_ov} if k not in "\n".join(texts)),
    }
    plan = {
        "schema": "srte-plan/v1", "input": input_abs, "input_sha256": doc.sha256, "output": out_abs,
        "packs": selected, "config": cfg, "segmentation": seg_meta,
        "changes": changes, "contextual": contextual, "title_candidates": title_candidates,
        "missing_gloss": missing_gloss, "decisions": decisions,
        "audit": audit, "report": report,
        "stats": {"cues": len(base_cues), "source_cues": len(doc.cues), "changed_cues": len({c["position"] for c in changes}),
                  "changes": len(changes), "auto_changes": len(auto_ids), "pending_changes": len(pending_ids),
                  "contextual": len(contextual), "missing_gloss": len(missing_gloss),
                  "audit_errors": audit["summary"]["errors"], "audit_warnings": audit["summary"]["warnings"]},
        "auto_change_ids": auto_ids, "pending_change_ids": pending_ids,
    }
    return plan


def validate_plan(plan: object) -> dict:
    if not isinstance(plan, dict) or plan.get("schema") != "srte-plan/v1":
        raise SrtError("INVALID_PLAN", "plan must be a srte-plan/v1 object")
    required = ["input", "input_sha256", "output", "changes", "stats"]
    missing = [k for k in required if k not in plan]
    if missing:
        raise SrtError("INVALID_PLAN", f"plan missing field(s): {', '.join(missing)}")
    if not isinstance(plan["input"], str) or not isinstance(plan["output"], str) or not isinstance(plan["changes"], list):
        raise SrtError("INVALID_PLAN", "plan input/output/changes have invalid types")
    for change in plan["changes"]:
        if not isinstance(change, dict):
            raise SrtError("INVALID_PLAN", "each change must be an object")
        needed = ["id", "cue", "position", "start", "end", "before", "after", "rule", "confidence_key", "confidence", "auto"]
        if any(k not in change for k in needed):
            raise SrtError("INVALID_PLAN", "change entry missing required field")
        if not isinstance(change["id"], int) or not isinstance(change["position"], int):
            raise SrtError("INVALID_PLAN", "change id/position must be integers")
        if not isinstance(change["start"], int) or not isinstance(change["end"], int) or change["start"] > change["end"]:
            raise SrtError("INVALID_PLAN", "change offsets are invalid")
        if not isinstance(change["before"], str) or not isinstance(change["after"], str):
            raise SrtError("INVALID_PLAN", "change before/after must be strings")
        if not isinstance(change["confidence"], (int, float)) or not isinstance(change["auto"], bool):
            raise SrtError("INVALID_PLAN", "change confidence/auto invalid")
        key = change.get("confidence_key")
        if key not in CONFIDENCE_TABLE or key not in RULE_ALLOWED_KEYS.get(change.get("rule"), set()):
            raise SrtError("INVALID_PLAN", f"confidence_key {key!r} is not allowed for rule {change.get('rule')!r}")
    return plan


def _approve_set(approve: str | None, all_ids: set[int], auto_ids: set[int], reject: list[int]) -> set[int]:
    if approve is None or approve == "auto":
        selected = set(auto_ids)
    elif approve == "all":
        selected = set(all_ids)
    elif approve == "none":
        selected = set()
    else:
        try:
            ids = {int(p.strip()) for p in approve.split(",") if p.strip()}
        except ValueError as exc:
            raise SrtError("INVALID_ARGS", "--approve expects auto, all, none, or comma-separated ids") from exc
        unknown = ids - all_ids
        if unknown:
            raise SrtError("INVALID_ARGS", f"unknown change id(s): {sorted(unknown)}")
        selected = set(auto_ids) | ids
    rej = set(reject)
    unknown_rej = rej - all_ids
    if unknown_rej:
        raise SrtError("INVALID_ARGS", f"unknown reject id(s): {sorted(unknown_rej)}")
    return selected - rej


def apply_plan(plan: dict, *, approve: str | None = "auto", reject: list[int] | None = None,
               output_override: str | None = None, overwrite: bool = False) -> dict:
    plan = validate_plan(plan)
    reject = list(reject or [])
    input_path = plan["input"]
    target = str(Path(output_override).resolve()) if output_override else plan["output"]
    if os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(input_path)):
        raise SrtError("INVALID_ARGS", "output path must differ from input path")
    try:
        raw = Path(input_path).read_bytes()
    except OSError as exc:
        raise SrtError("INVALID_ARGS", f"cannot read input: {exc}") from exc
    import hashlib
    if hashlib.sha256(raw).hexdigest() != plan["input_sha256"]:
        raise SrtError("PLAN_STALE", "input file changed since the plan was created; rebuild the plan")
    doc = read_srt(input_path)
    base_cues = _cues_from_base(plan) if plan.get("segmentation") else doc.cues
    changes = plan["changes"]
    # validate offsets & rules
    by_pos: dict[int, list[dict]] = {}
    for ch in changes:
        pos = ch["position"]
        if pos < 1 or pos > len(base_cues):
            raise SrtError("INVALID_PLAN", f"change {ch['id']} has out-of-range cue position")
        cue = base_cues[pos - 1]
        if cue.index != ch["cue"]:
            raise SrtError("INVALID_PLAN", f"change {ch['id']} cue number mismatch")
        if ch["end"] > len(cue.text) or cue.text[ch["start"]:ch["end"]] != ch["before"]:
            raise SrtError("INVALID_PLAN", f"change {ch['id']} does not match base text")
        by_pos.setdefault(pos, []).append(ch)
    all_ids = {c["id"] for c in changes}
    auto_ids = {c["id"] for c in changes if is_auto_key(c["confidence_key"])}
    selected = _approve_set(approve, all_ids, auto_ids, reject)
    result_base = {"schema": "srte-apply/v1", "input": input_path, "target": target,
                   "applied_ids": sorted(selected), "rejected_ids": sorted(set(reject)),
                   "auto_ids": sorted(auto_ids), "unapproved_ids": sorted(all_ids - selected),
                   "packs": plan.get("packs", []), "segmentation_applied": bool(plan.get("segmentation"))}
    # no text changes case
    if not changes:
        if plan.get("segmentation"):
            out_text = format_srt(base_cues)
            parse_srt_text(out_text)
            atomic_write_text(target, out_text, overwrite=overwrite)
            return result_base | {"status": "APPLIED", "output": target, "written": True, "copied": False,
                                  "detail": "no text changes; segmented structure written"}
        atomic_write_text(target, format_srt(base_cues), overwrite=overwrite)
        return result_base | {"status": "NO_CHANGES", "output": target, "written": True, "copied": True,
                              "detail": "no changes required; copied input to output"}
    if not selected:
        return result_base | {"status": "REJECTED", "output": None, "written": False, "detail": "no change approved; output not written"}
    new_cues = []
    for pos, cue in enumerate(base_cues, 1):
        cue_changes = sorted(by_pos.get(pos, []), key=lambda c: (c["start"], c["end"], c["id"]))
        if not cue_changes:
            new_cues.append(cue); continue
        original = cue.text; parts = []; cursor = 0
        for ch in cue_changes:
            if ch["start"] < cursor:
                raise SrtError("INVALID_PLAN", f"overlapping changes on cue position {pos}")
            parts.append(original[cursor:ch["start"]])
            parts.append(ch["after"] if ch["id"] in selected else original[ch["start"]:ch["end"]])
            cursor = ch["end"]
        parts.append(original[cursor:])
        new_cues.append(cue.with_text("".join(parts)))
    out_text = format_srt(new_cues)
    try:
        out_doc = parse_srt_text(out_text)
    except SrtError as exc:
        raise SrtError("INVALID_PLAN", f"generated output invalid: {exc}") from exc
    audit = run_audit(out_doc, raw_doc=doc, structure_doc=SrtDocument(cues=base_cues))
    if audit["errors"]:
        return result_base | {"status": "FAILED", "reason_code": "AUDIT_ERROR", "output": None,
                              "written": False, "audit": audit, "detail": "audit found ERROR; output not written"}
    atomic_write_text(target, out_text, overwrite=overwrite)
    return result_base | {"status": "APPLIED", "output": target, "written": True, "copied": False,
                          "audit": audit, "detail": f"applied {len(selected)} of {len(all_ids)} change(s)"}
