"""Single CLI entry for SRT Enhancer (stdlib only)."""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path

from . import __version__
from .audit import run_audit
from .config import (DEFAULT_CONFIG, ConfigError, default_glossary, export_bundle, import_bundle, load_config,
                     load_glossary, parse_pref_overrides, resolve_storage, save_config_file, save_glossary_file,
                     update_builtin_gloss, validate_bundle, validate_config, validate_glossary)
from .packs import PACK_IDS, PACK_LABELS, apply_glossary, load_all_packs, lookup_terms, merge_packs, validate_pack
from .planner import apply_plan, build_plan
from .srt_io import OutputExistsError, SrtError, atomic_write_text, read_srt


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SrtError("INVALID_ARGS", message)


def _dump(data: dict) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _human(msg: str) -> None:
    sys.stderr.write(msg + "\n")


def _packs(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise SrtError("INVALID_ARGS", "--packs needs at least one pack id")
    for p in parts:
        if p not in PACK_IDS:
            raise SrtError("INVALID_ARGS", f"unknown data pack: {p}")
    return parts


def _read_json_arg(value: str, code: str):
    text = value.strip()
    if text.startswith("{") or text.startswith("["):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise SrtError(code, f"invalid JSON: {exc}") from exc
    try:
        return json.loads(Path(value).read_text(encoding="utf-8"))
    except OSError as exc:
        raise SrtError(code, f"cannot read {value}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SrtError(code, f"invalid JSON in {value}: {exc}") from exc


def _seg_value(value: str | None):
    if value is None:
        return None
    if Path(value).exists():
        return value
    if value.strip().startswith("{"):
        return json.loads(value)
    raise SrtError("INVALID_ARGS", f"segmentation file not found: {value}")


def cmd_check(args) -> int:
    doc = read_srt(args.input)
    _dump({"schema": "srte-check/v1", "status": "ok", "input": str(Path(args.input).resolve()),
           "encoding": doc.encoding, "sha256": doc.sha256, "cues": len(doc.cues)})
    return 0


def cmd_plan(args) -> int:
    storage = resolve_storage(input_path=args.input, workspace_dir=args.workspace_dir, scope=args.scope,
                              config_arg=args.config, glossary_arg=args.glossary)
    base_cfg = load_config(storage, explicit=bool(args.config))
    glo = load_glossary(storage, explicit=bool(args.glossary))
    cfg, sources = parse_pref_overrides(args.mixed_typesetting, args.title_marking, args.terminology_annotation, base_cfg)
    if not storage.config_exists:
        for k in list(sources):
            if sources[k] == "config":
                sources[k] = "default"
    plan = build_plan(
        args.input, config=cfg, config_exists=storage.config_exists,
        storage_report=storage.as_report(), glossary=glo, selected_packs=_packs(args.packs),
        overrides=_read_json_arg(args.overrides, "INVALID_ARGS") if args.overrides else None,
        web_overrides=_read_json_arg(args.web_overrides, "INVALID_ARGS") if args.web_overrides else None,
        ai_edits=_read_json_arg(args.ai_edits, "INVALID_AI_EDITS") if args.ai_edits else None,
        output_path=args.output, words_path=args.words,
        segmentation=_seg_value(args.segmentation), preference_sources=sources,
    )
    save_path = args.save
    if args.scratch_dir and not save_path:
        scratch = Path(args.scratch_dir)
        scratch.mkdir(parents=True, exist_ok=True)
        save_path = str(scratch / "plan.json")
    if save_path:
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(save_path, json.dumps(plan, ensure_ascii=False, indent=2) + "\n", overwrite=True)
    _dump(plan)
    _human(f"plan: {plan['stats']['changes']} change(s), pending={plan['stats']['pending_changes']}")
    return 0


def cmd_apply(args) -> int:
    plan = _read_json_arg(args.plan, "INVALID_PLAN")
    reject = []
    for part in (args.reject or "").split(","):
        if part.strip():
            try:
                reject.append(int(part.strip()))
            except ValueError as exc:
                raise SrtError("INVALID_ARGS", "--reject expects comma-separated ids") from exc
    result = apply_plan(plan, approve=args.approve, reject=reject, output_override=args.output, overwrite=args.overwrite)
    _dump(result)
    _human(f"{result['status']}: output={result.get('output')}")
    return 1 if result["status"] == "FAILED" else 0


def _terms(args) -> list[str]:
    sources = sum([bool(args.terms), args.terms_json is not None, args.terms_base64 is not None, args.terms_file is not None])
    if sources != 1:
        raise SrtError("INVALID_ARGS", "provide terms via positional, --terms-json, --terms-base64 or --terms-file (one only)")
    try:
        if args.terms:
            return list(args.terms)
        if args.terms_base64 is not None:
            return json.loads(base64.b64decode(args.terms_base64, validate=True).decode("utf-8"))
        if args.terms_json is not None:
            data = json.loads(args.terms_json)
        else:
            return [l.strip() for l in Path(args.terms_file).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, OSError) as exc:
        raise SrtError("INVALID_ARGS", f"invalid terms input: {exc}") from exc
    if not isinstance(data, list) or any(not isinstance(x, str) for x in data):
        raise SrtError("INVALID_ARGS", "terms must be a JSON array of strings")
    return data


def cmd_lookup(args) -> int:
    terms = _terms(args)
    storage = resolve_storage(workspace_dir=args.workspace_dir, config_arg=args.config, glossary_arg=args.glossary)
    cfg = load_config(storage, explicit=bool(args.config))
    glo = load_glossary(storage, explicit=bool(args.glossary))
    all_packs = load_all_packs()
    bundle = apply_glossary(merge_packs(_packs(args.packs) or ["general"], all_packs), glo)
    mode = args.match_mode or cfg.get("match_mode", "auto")
    results = lookup_terms(terms, bundle, mode=mode, rejected=glo.get("rejected", []))
    for item in results:
        for key in bundle.glosses:
            if item["term"].lower() == key.lower():
                item["gloss"] = {"term": key, "zh": bundle.glosses[key]}
                break
    _dump({"schema": "srte-lookup/v1", "packs": bundle.selected, "search_context": bundle.search_context, "results": results})
    return 0


def cmd_audit(args) -> int:
    out_doc = read_srt(args.input)
    raw_doc = read_srt(args.raw) if args.raw else None
    packs = load_all_packs()
    bundle = merge_packs(_packs(args.packs) or PACK_IDS, packs)
    result = run_audit(out_doc, raw_doc=raw_doc, mapping_keys=list(bundle.corrections.keys()))
    _dump({"schema": "srte-audit/v1", "status": result["status"], **result})
    return 1 if result["errors"] else 0


def cmd_packs(args) -> int:
    packs = load_all_packs()
    ids = [args.packs] if args.packs else PACK_IDS
    items = []
    for pid in ids:
        if pid not in packs:
            raise SrtError("INVALID_ARGS", f"unknown data pack: {pid}")
        p = packs[pid]
        items.append({"id": pid, "label": PACK_LABELS.get(pid, pid), "name": p["name"],
                      "corrections": len(p["corrections"]), "casing": len(p["casing"]),
                      "contextual": sum(len(v) for v in p["contextual"].values()),
                      "known_correct": len(p["known_correct"]), "glosses": len(p["glosses"]),
                      "keywords": len(p["keywords"]), "search_context": p.get("search_context", "")})
    _dump({"schema": "srte-packs/v1", "status": "ok", "packs": items})
    return 0


def cmd_config(args) -> int:
    action = args.config_action
    storage = resolve_storage(workspace_dir=args.workspace_dir, scope=args.scope, config_arg=args.config)
    if action == "show":
        cfg = load_config(storage, explicit=bool(args.config))
        _dump({"schema": "srte-config-show/v1", "status": "ok", "config": cfg,
               "config_exists": storage.config_exists, "needs_first_run": not storage.config_exists,
               "import_hint": None if storage.config_exists else "可先导入 srte-export.json，或完成首次偏好设置",
               "storage": storage.as_report()})
        return 0
    if action == "init":
        data = dict(DEFAULT_CONFIG)
        data.update(_set_pairs(args.set or []))
        data = validate_config(data)
        preview = {"status": "ok", "dry_run": bool(args.dry_run), "path": str(storage.config_path), "config": data}
        if args.dry_run:
            _dump(preview); return 0
        save_config_file(storage.config_path, data, overwrite=bool(args.force))
        bundle_path, _ = export_bundle(storage)
        _dump(preview | {"config_exists": True, "export_bundle": str(bundle_path)})
        return 0
    if action == "set":
        current = load_config(storage)
        before = dict(current)
        data = validate_config({**current, **_set_pairs(args.pairs or [])})
        preview = {"status": "ok", "dry_run": bool(args.dry_run), "path": str(storage.config_path),
                   "before": before, "after": data, "config": data}
        if args.dry_run:
            _dump(preview); return 0
        save_config_file(storage.config_path, data, overwrite=True)
        bundle_path, _ = export_bundle(storage)
        _dump(preview | {"export_bundle": str(bundle_path)})
        return 0
    raise SrtError("INVALID_ARGS", f"unknown config action: {action}")


def _set_pairs(pairs: list[str]) -> dict:
    out = {}
    for pair in pairs:
        if "=" not in pair:
            raise ConfigError("INVALID_ARGS", f"--set expects key=value, got {pair!r}")
        k, raw = pair.split("=", 1)
        v = raw.strip().lower()
        out[k.strip()] = True if v == "true" else False if v == "false" else raw.strip()
    return out


def cmd_glossary(args) -> int:
    action = args.glossary_action
    storage = resolve_storage(workspace_dir=args.workspace_dir, scope=args.scope, glossary_arg=args.glossary)
    if action == "show":
        data = load_glossary(storage, explicit=bool(args.glossary))
        _dump({"schema": "srte-glossary-show/v1", "status": "ok", "glossary": data,
               "path": str(storage.glossary_path), "exists": storage.glossary_exists,
               "storage": storage.as_report()})
        return 0
    if action == "add-gloss" and getattr(args, "target", "personal") == "builtin":
        pack_id = args.pack or ""
        if not pack_id:
            raise SrtError("INVALID_ARGS", "--target builtin requires --pack <id>")
        if args.dry_run:
            _dump({"status": "ok", "dry_run": True, "target": "builtin", "pack": pack_id,
                   "term": args.key, "zh": args.value})
            return 0
        res = update_builtin_gloss(pack_id, args.key, args.value)
        _dump({"status": "ok", "dry_run": False, "target": "builtin", **res})
        return 0
    current = load_glossary(storage)
    after = json.loads(json.dumps(current))
    if action == "add-term":
        after["terms"][args.key] = {"to": args.value, "note": args.note or ""}
    elif action == "add-gloss":
        after["glosses"][args.key] = args.value
    elif action == "add-casing":
        after["casing"][args.key.lower()] = args.value
    elif action == "reject":
        item = {"from": args.key, "to": args.value}
        if item not in after["rejected"]:
            after["rejected"].append(item)
    elif action == "unreject":
        after["rejected"] = [x for x in after["rejected"] if not (x["from"] == args.key and x["to"] == args.value)]
    elif action == "remove-term":
        if args.key not in after["terms"]:
            raise SrtError("INVALID_ARGS", f"term not found: {args.key}")
        del after["terms"][args.key]
    elif action == "remove-gloss":
        if args.key not in after["glosses"]:
            raise SrtError("INVALID_ARGS", f"gloss not found: {args.key}")
        del after["glosses"][args.key]
    elif action == "remove-casing":
        if args.key.lower() not in after["casing"]:
            raise SrtError("INVALID_ARGS", f"casing not found: {args.key}")
        del after["casing"][args.key.lower()]
    else:
        raise SrtError("INVALID_ARGS", f"unknown glossary action: {action}")
    after = validate_glossary(after)
    preview = {"status": "ok", "dry_run": bool(args.dry_run), "path": str(storage.glossary_path),
               "before": current, "after": after, "glossary": after}
    if args.dry_run:
        _dump(preview); return 0
    save_glossary_file(storage.glossary_path, after, overwrite=True)
    bundle_path, _ = export_bundle(storage)
    _dump(preview | {"export_bundle": str(bundle_path)})
    return 0


def cmd_export(args) -> int:
    storage = resolve_storage(workspace_dir=args.workspace_dir, scope=args.scope, config_arg=args.config)
    path, bundle = export_bundle(storage, args.dest)
    _dump({"status": "ok", "exported": str(path), "bundle": bundle})
    return 0


def cmd_import(args) -> int:
    storage = resolve_storage(workspace_dir=args.workspace_dir, scope=args.scope)
    if args.dry_run:
        data = json.loads(Path(args.src).read_text(encoding="utf-8"))
        validate_bundle(data)
        _dump({"status": "ok", "dry_run": True, "source": args.src, "target_scope": storage.scope})
        return 0
    res = import_bundle(args.src, storage, mode=args.mode)
    _dump(res)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="srt_enhancer.py", description="SRT Enhancer deterministic engine")
    p.add_argument("--version", action="version", version=f"srte {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    def add_input_cmd(name, **kw):
        sp = sub.add_parser(name, **kw); sp.add_argument("input"); return sp
    add_input_cmd("check", help="validate SRT structure")
    sp = add_input_cmd("plan", help="generate a structured enhancement plan")
    sp.add_argument("--packs", help="comma-separated data packs (general always loaded)")
    sp.add_argument("--config"); sp.add_argument("--glossary")
    sp.add_argument("--workspace-dir"); sp.add_argument("--scope", choices=["workspace", "user"])
    sp.add_argument("--overrides"); sp.add_argument("--web-overrides"); sp.add_argument("--ai-edits")
    sp.add_argument("--output"); sp.add_argument("--save"); sp.add_argument("--scratch-dir")
    sp.add_argument("--words"); sp.add_argument("--segmentation")
    sp.add_argument("--mixed-typesetting", choices=["on", "off"])
    sp.add_argument("--title-marking", choices=["on", "off"])
    sp.add_argument("--terminology-annotation", choices=["on", "off"])
    sp = sub.add_parser("apply", help="apply approved changes atomically")
    sp.add_argument("plan"); sp.add_argument("--approve", default="auto")
    sp.add_argument("--reject"); sp.add_argument("--output")
    sp.add_argument("--overwrite", action="store_true")
    sp = sub.add_parser("lookup", help="look up candidate terms")
    sp.add_argument("terms", nargs="*"); sp.add_argument("--terms-json"); sp.add_argument("--terms-base64")
    sp.add_argument("--terms-file"); sp.add_argument("--packs"); sp.add_argument("--config")
    sp.add_argument("--glossary"); sp.add_argument("--workspace-dir")
    sp.add_argument("--match-mode", choices=["exact", "auto"])
    sp = add_input_cmd("audit", help="audit enhanced SRT for regression signals")
    sp.add_argument("--raw"); sp.add_argument("--packs")
    sp = sub.add_parser("packs", help="list data packs"); sp.add_argument("--packs")
    sp = sub.add_parser("config", help="manage preferences")
    csub = sp.add_subparsers(dest="config_action", required=True)
    for action in ("show", "init", "set"):
        c = csub.add_parser(action)
        c.add_argument("--config"); c.add_argument("--workspace-dir")
        c.add_argument("--scope", choices=["workspace", "user"])
        if action == "init":
            c.add_argument("--set", action="append", default=[]); c.add_argument("--force", action="store_true")
            c.add_argument("--dry-run", action="store_true")
        elif action == "set":
            c.add_argument("pairs", nargs="+"); c.add_argument("--dry-run", action="store_true")
    sp = sub.add_parser("glossary", help="manage personal glossary")
    gsub = sp.add_subparsers(dest="glossary_action", required=True)
    def gcmd(name, key=True, value=False, note=False, target=False, pack=False):
        g = gsub.add_parser(name)
        if key: g.add_argument("key")
        if value: g.add_argument("value")
        if note: g.add_argument("--note", default="")
        if target:
            g.add_argument("--target", choices=["personal", "builtin"], default="personal")
            g.add_argument("--pack")
        g.add_argument("--glossary"); g.add_argument("--workspace-dir")
        g.add_argument("--scope", choices=["workspace", "user"]); g.add_argument("--dry-run", action="store_true")
        return g
    g = gsub.add_parser("show"); g.add_argument("--glossary"); g.add_argument("--workspace-dir")
    g.add_argument("--scope", choices=["workspace", "user"])
    gcmd("add-term", value=True, note=True)
    gcmd("add-gloss", value=True, target=True, pack=True)
    gcmd("add-casing", value=True)
    gcmd("reject", value=True)
    gcmd("unreject", value=True)
    gcmd("remove-term"); gcmd("remove-gloss"); gcmd("remove-casing")
    sp = sub.add_parser("export", help="export config + glossary bundle")
    sp.add_argument("dest"); sp.add_argument("--config"); sp.add_argument("--workspace-dir")
    sp.add_argument("--scope", choices=["workspace", "user"])
    sp = sub.add_parser("import", help="import config + glossary bundle")
    sp.add_argument("src"); sp.add_argument("--mode", choices=["merge", "replace"], default="merge")
    sp.add_argument("--workspace-dir"); sp.add_argument("--scope", choices=["workspace", "user"])
    sp.add_argument("--dry-run", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        handlers = {"check": cmd_check, "plan": cmd_plan, "apply": cmd_apply, "lookup": cmd_lookup,
                    "audit": cmd_audit, "packs": cmd_packs, "config": cmd_config, "glossary": cmd_glossary,
                    "export": cmd_export, "import": cmd_import}
        return handlers[args.command](args)
    except SrtError as exc:
        code = exc.code
        invalid = code in ("INVALID_ARGS", "INVALID_PLAN", "INVALID_AI_EDITS", "INVALID_ENCODING") or code.startswith(("EXPECTED_", "MISSING_", "INVALID_", "EMPTY_", "TIMESTAMP_"))
        status = "INVALID_ARGS" if invalid else "FAILED"
        payload = {"schema": "srte-error/v1", "status": status, "reason_code": code, "error_code": code,
                   "message": exc.message}
        if exc.line is not None:
            payload["line"] = exc.line
        _dump(payload)
        _human(f"{status} [{code}]: {exc.message}" + (f" (line {exc.line})" if exc.line is not None else ""))
        if code in ("PLAN_STALE",):
            return 4
        if code in ("OUTPUT_EXISTS", "WRITE_FAILED", "OUTPUT_DIR_MISSING"):
            return 3
        if code in ("AUDIT_ERROR",):
            return 1
        return 2
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover
        _dump({"schema": "srte-error/v1", "status": "FAILED", "reason_code": "INTERNAL_ERROR", "error_code": "INTERNAL_ERROR", "message": str(exc)})
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
