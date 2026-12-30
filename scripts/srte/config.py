"""Config, personal glossary, storage scopes, export bundle and built-in pack updates."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .srt_io import OutputExistsError, SrtError, atomic_write_text

CONFIG_FILE = "config.json"
GLOSSARY_FILE = "glossary.json"
BUNDLE_FILE = "srte-export.json"
STORE_DIR = ".srt-enhancer"
SKILL_ROOT = Path(__file__).resolve().parents[2]
PACK_DIR = SKILL_ROOT / "data" / "packs"
REPORT_PATH = SKILL_ROOT / "data" / "migration-report.json"

DEFAULT_CONFIG = {
    "schema": "srte-config/v1",
    "mixed_typesetting": True,
    "terminology_annotation": False,
    "title_marking": True,
    "language": "zh",
    "match_mode": "auto",
}
CONFIG_KEYS = set(DEFAULT_CONFIG)


class ConfigError(SrtError):
    pass


def validate_config(data: object) -> dict:
    if not isinstance(data, dict):
        raise ConfigError("INVALID_ARGS", "config must be a JSON object")
    unknown = sorted(set(data) - CONFIG_KEYS)
    if unknown:
        raise ConfigError("INVALID_ARGS", f"unknown config field(s): {', '.join(unknown)}")
    merged = dict(DEFAULT_CONFIG)
    merged.update(data)
    if merged.get("schema") != "srte-config/v1":
        raise ConfigError("INVALID_ARGS", "config schema must be 'srte-config/v1'")
    for key in ("mixed_typesetting", "terminology_annotation", "title_marking"):
        if not isinstance(merged.get(key), bool):
            raise ConfigError("INVALID_ARGS", f"{key} must be boolean")
    if merged.get("language") not in ("zh", "en", "ja", "ko"):
        raise ConfigError("INVALID_ARGS", "language must be one of zh/en/ja/ko")
    if merged.get("match_mode") not in ("exact", "auto"):
        raise ConfigError("INVALID_ARGS", "match_mode must be exact or auto")
    return merged


def validate_glossary(data: object) -> dict:
    if not isinstance(data, dict):
        raise ConfigError("INVALID_ARGS", "glossary must be a JSON object")
    allowed = {"schema", "terms", "glosses", "casing", "rejected"}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError("INVALID_ARGS", f"unknown glossary field(s): {', '.join(unknown)}")
    if data.get("schema", "srte-glossary/v1") != "srte-glossary/v1":
        raise ConfigError("INVALID_ARGS", "glossary schema must be 'srte-glossary/v1'")
    terms = data.get("terms", {})
    glosses = data.get("glosses", {})
    casing = data.get("casing", {})
    rejected = data.get("rejected", [])
    if not isinstance(terms, dict) or not isinstance(glosses, dict) or not isinstance(casing, dict) or not isinstance(rejected, list):
        raise ConfigError("INVALID_ARGS", "terms/glosses/casing must be objects and rejected a list")
    clean_terms = {}
    for key, value in terms.items():
        if not isinstance(key, str) or not key.strip():
            raise ConfigError("INVALID_ARGS", "term keys must be non-empty strings")
        if isinstance(value, str):
            value = {"to": value, "note": ""}
        if not isinstance(value, dict) or set(value) - {"to", "note"}:
            raise ConfigError("INVALID_ARGS", f"term {key!r} must be {{'to', 'note'}}")
        to, note = value.get("to"), value.get("note", "")
        if not isinstance(to, str) or not to.strip() or not isinstance(note, str):
            raise ConfigError("INVALID_ARGS", f"term {key!r} has invalid to/note")
        clean_terms[key] = {"to": to, "note": note}
    clean_glosses = {}
    for key, value in glosses.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip():
            raise ConfigError("INVALID_ARGS", "glosses must map non-empty terms to Chinese glosses")
        clean_glosses[key] = value.strip()
    clean_casing = {}
    for key, value in casing.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, str) or not value.strip():
            raise ConfigError("INVALID_ARGS", "casing must map non-empty lower-case keys to strings")
        clean_casing[key.lower()] = value
    clean_rejected = []
    for item in rejected:
        if not isinstance(item, dict) or set(item) != {"from", "to"}:
            raise ConfigError("INVALID_ARGS", "rejected entries must be {'from', 'to'}")
        if not all(isinstance(item[k], str) and item[k] for k in ("from", "to")):
            raise ConfigError("INVALID_ARGS", "rejected entries need non-empty from/to")
        if item not in clean_rejected:
            clean_rejected.append(item)
    return {"schema": "srte-glossary/v1", "terms": clean_terms, "glosses": clean_glosses,
            "casing": clean_casing, "rejected": clean_rejected}


def validate_bundle(data: object) -> dict:
    if not isinstance(data, dict) or data.get("schema") != "srte-export/v1":
        raise ConfigError("INVALID_ARGS", "export bundle must use schema 'srte-export/v1'")
    if "config" not in data or "glossary" not in data:
        raise ConfigError("INVALID_ARGS", "export bundle needs config and glossary")
    return {
        "schema": "srte-export/v1",
        "exported_at": data.get("exported_at", ""),
        "config": validate_config(data["config"]),
        "glossary": validate_glossary(data["glossary"]),
    }


def default_glossary() -> dict:
    return {"schema": "srte-glossary/v1", "terms": {}, "glosses": {}, "casing": {}, "rejected": []}


def user_dir() -> Path:
    if os.name == "nt":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "srt-enhancer"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "srt-enhancer"


def _read_json(path: Path, label: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError("INVALID_ARGS", f"cannot read {label} {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError("INVALID_ARGS", f"invalid JSON in {label} {path}: {exc}") from exc


@dataclass
class Storage:
    scope: str
    root: Path
    store_dir: Path
    config_path: Path
    glossary_path: Path
    bundle_path: Path
    config_exists: bool
    glossary_exists: bool

    def as_report(self) -> dict:
        return {
            "scope": self.scope,
            "root": str(self.root),
            "config_path": str(self.config_path),
            "glossary_path": str(self.glossary_path),
            "bundle_path": str(self.bundle_path),
            "config_exists": self.config_exists,
            "glossary_exists": self.glossary_exists,
        }


def resolve_storage(
    *,
    input_path: str | None = None,
    workspace_dir: str | None = None,
    scope: str | None = None,
    config_arg: str | None = None,
    glossary_arg: str | None = None,
) -> Storage:
    if scope not in (None, "workspace", "user"):
        raise ConfigError("INVALID_ARGS", "scope must be workspace or user")
    ws_root = workspace_dir or os.environ.get("SRT_ENHANCER_WORKSPACE_DIR")
    if ws_root:
        root = Path(ws_root).resolve()
    elif input_path:
        root = Path(input_path).resolve().parent
    else:
        root = Path.cwd().resolve()
    workspace_dir_path = root / STORE_DIR
    chosen = scope
    if chosen is None:
        chosen = "workspace" if workspace_dir_path.exists() else "user"
    store = workspace_dir_path if chosen == "workspace" else user_dir()
    env_cfg = os.environ.get("SRT_ENHANCER_CONFIG")
    env_glo = os.environ.get("SRT_ENHANCER_GLOSSARY")
    cfg_path = Path(config_arg or env_cfg) if (config_arg or env_cfg) else store / CONFIG_FILE
    glo_path = Path(glossary_arg or env_glo) if (glossary_arg or env_glo) else store / GLOSSARY_FILE
    if config_arg and not cfg_path.exists():
        raise ConfigError("INVALID_ARGS", f"config file not found: {cfg_path}")
    if glossary_arg and not glo_path.exists():
        raise ConfigError("INVALID_ARGS", f"glossary file not found: {glo_path}")
    bundle_path = store / BUNDLE_FILE
    return Storage(chosen, root, store, cfg_path, glo_path, bundle_path, cfg_path.exists(), glo_path.exists())


def load_config(storage: Storage, explicit: bool = False) -> dict:
    if not storage.config_path.exists():
        if explicit:
            raise ConfigError("INVALID_ARGS", f"config file not found: {storage.config_path}")
        return dict(DEFAULT_CONFIG)
    return validate_config(_read_json(storage.config_path, "config"))


def load_glossary(storage: Storage, explicit: bool = False) -> dict:
    if not storage.glossary_path.exists():
        if explicit:
            raise ConfigError("INVALID_ARGS", f"glossary file not found: {storage.glossary_path}")
        return default_glossary()
    return validate_glossary(_read_json(storage.glossary_path, "glossary"))


def save_config_file(path: Path, data: dict, overwrite: bool = True) -> dict:
    validated = validate_config(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        atomic_write_text(path, json.dumps(validated, ensure_ascii=False, indent=2) + "\n", overwrite=overwrite)
    except OutputExistsError as exc:
        raise SrtError("OUTPUT_EXISTS", f"config already exists: {path}") from exc
    return validated


def save_glossary_file(path: Path, data: dict, overwrite: bool = True) -> dict:
    validated = validate_glossary(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        atomic_write_text(path, json.dumps(validated, ensure_ascii=False, indent=2) + "\n", overwrite=overwrite)
    except OutputExistsError as exc:
        raise SrtError("OUTPUT_EXISTS", f"glossary already exists: {path}") from exc
    return validated


def export_bundle(storage: Storage, dest: str | None = None) -> tuple[Path, dict]:
    bundle = {
        "schema": "srte-export/v1",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "config": load_config(storage),
        "glossary": load_glossary(storage),
    }
    target = Path(dest).resolve() if dest else storage.bundle_path
    target.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(target, json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", overwrite=True)
    return target, bundle


def import_bundle(src: str, storage: Storage, mode: str = "merge") -> dict:
    if mode not in ("merge", "replace"):
        raise ConfigError("INVALID_ARGS", "import mode must be merge or replace")
    incoming = validate_bundle(_read_json(Path(src), "export bundle"))
    current_cfg = load_config(storage)
    current_glo = load_glossary(storage)
    cfg_conflicts, glo_conflicts = [], []
    cfg_exists = storage.config_path.exists()
    glo_exists = storage.glossary_path.exists()
    if mode == "replace" or not cfg_exists:
        new_cfg = dict(incoming["config"])
    else:
        new_cfg = dict(current_cfg)
        for key, value in incoming["config"].items():
            if key == "schema":
                continue
            if key in new_cfg and new_cfg[key] != value:
                cfg_conflicts.append(key)
            elif key not in new_cfg:
                new_cfg[key] = value
    if mode == "replace" or not glo_exists:
        new_glo = dict(incoming["glossary"])
    else:
        new_glo = {
            "schema": "srte-glossary/v1",
            "terms": dict(current_glo["terms"]),
            "glosses": dict(current_glo["glosses"]),
            "casing": dict(current_glo["casing"]),
            "rejected": list(current_glo["rejected"]),
        }
        for key, value in incoming["glossary"]["terms"].items():
            if key in new_glo["terms"] and new_glo["terms"][key] != value:
                glo_conflicts.append(f"terms:{key}")
            elif key not in new_glo["terms"]:
                new_glo["terms"][key] = value
        for key, value in incoming["glossary"]["glosses"].items():
            if key in new_glo["glosses"] and new_glo["glosses"][key] != value:
                glo_conflicts.append(f"glosses:{key}")
            elif key not in new_glo["glosses"]:
                new_glo["glosses"][key] = value
        for key, value in incoming["glossary"]["casing"].items():
            if key in new_glo["casing"] and new_glo["casing"][key] != value:
                glo_conflicts.append(f"casing:{key}")
            elif key not in new_glo["casing"]:
                new_glo["casing"][key] = value
        for item in incoming["glossary"]["rejected"]:
            if item not in new_glo["rejected"]:
                new_glo["rejected"].append(item)
    storage.config_path.parent.mkdir(parents=True, exist_ok=True)
    storage.glossary_path.parent.mkdir(parents=True, exist_ok=True)
    save_config_file(storage.config_path, new_cfg, overwrite=True)
    save_glossary_file(storage.glossary_path, new_glo, overwrite=True)
    bundle_path, _ = export_bundle(storage)
    return {
        "status": "APPLIED",
        "mode": mode,
        "config_path": str(storage.config_path),
        "glossary_path": str(storage.glossary_path),
        "export_bundle": str(bundle_path),
        "config_conflicts": cfg_conflicts,
        "glossary_conflicts": glo_conflicts,
    }


def update_builtin_gloss(pack_id: str, term: str, zh: str, pack_dir: Path | None = None) -> dict:
    if not term.strip() or not zh.strip():
        raise ConfigError("INVALID_ARGS", "gloss term and meaning must be non-empty")
    base = pack_dir or PACK_DIR
    path = base / f"{pack_id}.json"
    if not path.exists():
        raise ConfigError("INVALID_ARGS", f"unknown built-in pack: {pack_id}")
    data = _read_json(path, "pack")
    from .packs import validate_pack
    validate_pack(data, pack_id)
    data.setdefault("glosses", {})[term] = zh.strip()
    validate_pack(data, pack_id)
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", overwrite=True)
    report_path = REPORT_PATH
    if report_path.exists():
        report = _read_json(report_path, "migration report")
        packs_report = report.get("packs", {})
        if pack_id in packs_report:
            old = packs_report[pack_id].get("glosses", 0)
            packs_report[pack_id]["glosses"] = len(data["glosses"])
            report["total_glosses"] = max(0, report.get("total_glosses", 0) - old + len(data["glosses"]))
            atomic_write_text(report_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n", overwrite=True)
    return {"pack": pack_id, "term": term, "zh": zh.strip(), "pack_path": str(path), "gloss_count": len(data["glosses"])}


def parse_pref_overrides(mixed: str | None, title: str | None, annotation: str | None, base: dict) -> tuple[dict, dict]:
    sources = {k: "config" for k in ("mixed_typesetting", "title_marking", "terminology_annotation")}
    cfg = dict(base)
    for key, raw in (("mixed_typesetting", mixed), ("title_marking", title), ("terminology_annotation", annotation)):
        if raw is None:
            continue
        if raw not in ("on", "off"):
            raise ConfigError("INVALID_ARGS", f"--{key.replace('_', '-')} must be on or off")
        cfg[key] = raw == "on"
        sources[key] = "override"
    return cfg, sources
