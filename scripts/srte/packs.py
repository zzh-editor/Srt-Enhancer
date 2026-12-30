"""Data pack loading, validation, merging, scoring and lookup (stdlib only)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .matching import has_cjk, normalize_term, try_replace
from .srt_io import SrtError

PACK_IDS = ["general", "dcc-3d", "realtime-game", "texturing", "ai-generation", "programming"]
PACK_LABELS = {"general": "通用", "dcc-3d": "三维制作", "realtime-game": "实时与游戏",
               "texturing": "材质贴图", "ai-generation": "AI 生成", "programming": "编程"}
PACK_DIR = Path(__file__).resolve().parents[2] / "data" / "packs"


class PackError(SrtError):
    pass


def _is_str_dict(value, allow_empty_values=False) -> bool:
    if not isinstance(value, dict):
        return False
    for k, v in value.items():
        if not isinstance(k, str) or not k.strip():
            return False
        if not allow_empty_values and (not isinstance(v, str) or not v.strip()):
            return False
    return True


def validate_pack(data: object, pack_id: str | None = None) -> dict:
    label = pack_id or "pack"
    if not isinstance(data, dict):
        raise PackError("INVALID_ARGS", f"{label}: pack must be an object")
    required = ["schema", "id", "name", "keywords", "corrections", "casing", "known_correct", "contextual", "glosses"]
    missing = [key for key in required if key not in data]
    if missing:
        raise PackError("INVALID_ARGS", f"{label}: missing field(s): {', '.join(missing)}")
    pid = data["id"]
    if pack_id and pid != pack_id:
        raise PackError("INVALID_ARGS", f"{label}: id {pid!r} does not match file name")
    if data["schema"] != "srte-pack/v1":
        raise PackError("INVALID_ARGS", f"{pid}: schema must be 'srte-pack/v1'")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise PackError("INVALID_ARGS", f"{pid}: name must be non-empty")
    if not isinstance(data["keywords"], list) or not all(isinstance(k, str) and k.strip() for k in data["keywords"]):
        raise PackError("INVALID_ARGS", f"{pid}: keywords must be a list of strings")
    for kw in data["keywords"]:
        if re.search(r"[\u4e00-\u9fff]", kw) and len(kw.strip()) < 2:
            raise PackError("INVALID_ARGS", f"{pid}: CJK keyword {kw!r} must be at least 2 characters")
    if not isinstance(data["corrections"], dict):
        raise PackError("INVALID_ARGS", f"{pid}: corrections must be an object")
    for key, value in data["corrections"].items():
        if not isinstance(key, str) or not key.strip() or not isinstance(value, dict) or not isinstance(value.get("to"), str) or not value["to"].strip():
            raise PackError("INVALID_ARGS", f"{pid}: invalid correction {key!r}")
        if not isinstance(value.get("note", ""), str):
            raise PackError("INVALID_ARGS", f"{pid}: correction {key!r} note must be string")
        if key.lower() == value["to"].lower():
            raise PackError("INVALID_ARGS", f"{pid}: correction {key!r} maps to itself")
        if re.search(r"[\u4e00-\u9fff]", key) and re.search(r"[A-Za-z]", value["to"]):
            raise PackError("INVALID_ARGS", f"{pid}: correction {key!r} maps CJK text to Latin target {value['to']!r}; use contextual review or personal overrides")
    if not _is_str_dict(data["casing"]):
        raise PackError("INVALID_ARGS", f"{pid}: casing must map non-empty strings to strings")
    for key in data["casing"]:
        if key != key.lower():
            raise PackError("INVALID_ARGS", f"{pid}: casing key {key!r} must be lower-case")
    if not isinstance(data["known_correct"], list) or not all(isinstance(x, str) and x for x in data["known_correct"]):
        raise PackError("INVALID_ARGS", f"{pid}: known_correct must be a list of strings")
    if not isinstance(data["contextual"], dict):
        raise PackError("INVALID_ARGS", f"{pid}: contextual must be an object")
    for key, alts in data["contextual"].items():
        if not isinstance(key, str) or not key.strip() or not isinstance(alts, list):
            raise PackError("INVALID_ARGS", f"{pid}: invalid contextual entry {key!r}")
        for alt in alts:
            if not isinstance(alt, dict) or not isinstance(alt.get("to"), str) or not alt["to"].strip() or not isinstance(alt.get("note", ""), str):
                raise PackError("INVALID_ARGS", f"{pid}: contextual {key!r} needs to/note")
    if not _is_str_dict(data["glosses"]):
        raise PackError("INVALID_ARGS", f"{pid}: glosses must map terms to Chinese meanings")
    for key, value in data["glosses"].items():
        if not re.search(r"[A-Za-z]", key) or not re.search(r"[\u4e00-\u9fff]", value):
            raise PackError("INVALID_ARGS", f"{pid}: gloss {key!r} must be an English term with Chinese meaning")
    if pid == "general":
        for key in ("compounds", "compound_fixups", "compact_units", "titles", "title_aliases", "game_cues", "film_cues", "title_tool_blacklist"):
            if key not in data:
                raise PackError("INVALID_ARGS", f"general: missing {key}")
        if (not _is_str_dict(data["compounds"]) or not _is_str_dict(data["compound_fixups"])
                or not _is_str_dict(data["titles"]) or not _is_str_dict(data["title_aliases"])):
            raise PackError("INVALID_ARGS", "general: compounds/compound_fixups/titles/title_aliases must be string maps")
        for key in ("compact_units", "game_cues", "film_cues", "title_tool_blacklist"):
            if not isinstance(data[key], list) or not all(isinstance(x, str) for x in data[key]):
                raise PackError("INVALID_ARGS", f"general: {key} must be a list of strings")
    return data


def load_pack(pack_id: str, directory: Path | None = None) -> dict:
    base = directory or PACK_DIR
    path = base / f"{pack_id}.json"
    if not path.exists():
        raise PackError("INVALID_ARGS", f"unknown data pack: {pack_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PackError("INVALID_ARGS", f"{path.name}: {exc}") from exc
    return validate_pack(data, pack_id)


def available_pack_ids(directory: Path | None = None) -> list[str]:
    base = directory or PACK_DIR
    return sorted(p.stem for p in base.glob("*.json") if not p.stem.startswith("_"))


def load_all_packs(directory: Path | None = None) -> dict[str, dict]:
    base = directory or PACK_DIR
    result = {pid: load_pack(pid, base) for pid in available_pack_ids(base)}
    missing = [pid for pid in PACK_IDS if pid not in result]
    if missing:
        raise PackError("INVALID_ARGS", f"missing required pack(s): {', '.join(missing)}")
    return result


def normalize_selected(selected: list[str] | None) -> list[str]:
    if not selected:
        return ["general"]
    ordered: list[str] = []
    for pid in ["general", *selected]:
        pid = pid.strip()
        if not pid or pid in ordered:
            continue
        if pid not in PACK_IDS:
            raise PackError("INVALID_ARGS", f"unknown data pack: {pid}")
        ordered.append(pid)
    return ordered


@dataclass
class PackBundle:
    selected: list[str]
    corrections: dict[str, dict] = field(default_factory=dict)
    casing: dict[str, str] = field(default_factory=dict)
    contextual: dict[str, list[dict]] = field(default_factory=dict)
    known_correct: list[str] = field(default_factory=list)
    glosses: dict[str, str] = field(default_factory=dict)
    conflicts: list[dict] = field(default_factory=list)
    compounds: dict[str, str] = field(default_factory=dict)
    compound_fixups: dict[str, str] = field(default_factory=dict)
    compact_units: list[str] = field(default_factory=list)
    titles: dict[str, str] = field(default_factory=dict)
    title_aliases: dict[str, str] = field(default_factory=dict)
    game_cues: list[str] = field(default_factory=list)
    film_cues: list[str] = field(default_factory=list)
    title_tool_blacklist: list[str] = field(default_factory=list)
    keywords: dict[str, list[str]] = field(default_factory=dict)
    search_context: dict[str, str] = field(default_factory=dict)
    pack_stats: dict[str, dict] = field(default_factory=dict)


def merge_packs(pack_ids: list[str], all_packs: dict[str, dict] | None = None) -> PackBundle:
    all_packs = all_packs or load_all_packs()
    ordered = normalize_selected(pack_ids)
    for pid in ordered:
        if pid not in all_packs:
            raise PackError("INVALID_ARGS", f"unknown data pack: {pid}")
    bundle = PackBundle(selected=ordered)
    bundle.pack_stats = {pid: {"name": all_packs[pid]["name"], "label": PACK_LABELS.get(pid, pid),
                               "corrections": len(all_packs[pid]["corrections"]), "casing": len(all_packs[pid]["casing"]),
                               "contextual": sum(len(v) for v in all_packs[pid]["contextual"].values()),
                               "glosses": len(all_packs[pid]["glosses"])} for pid in ordered}
    seen_corr: dict[str, list[tuple[str, str, str]]] = {}
    seen_case: dict[str, list[tuple[str, str]]] = {}
    seen_gloss: dict[str, list[tuple[str, str]]] = {}
    for pid in ordered:
        pack = all_packs[pid]
        for key, value in pack["corrections"].items():
            seen_corr.setdefault(key, []).append((pid, value["to"], value.get("note", "")))
        for key, value in pack["casing"].items():
            seen_case.setdefault(key, []).append((pid, value))
        for key, value in pack["glosses"].items():
            seen_gloss.setdefault(key, []).append((pid, value))
        for key, alts in pack["contextual"].items():
            target = bundle.contextual.setdefault(key, [])
            for alt in alts:
                entry = {"to": alt["to"], "note": alt.get("note", ""), "pack": pid}
                if entry not in target:
                    target.append(entry)
        for item in pack["known_correct"]:
            if item not in bundle.known_correct:
                bundle.known_correct.append(item)
        bundle.keywords[pid] = list(pack["keywords"])
        bundle.search_context[pid] = pack.get("search_context", "")
    for key, entries in seen_corr.items():
        targets = {e[1] for e in entries}
        if len(targets) > 1:
            bundle.conflicts.append({"type": "corrections", "key": key,
                                     "values": [{"pack": e[0], "value": e[1]} for e in entries]})
        else:
            pid, to, note = entries[0]
            bundle.corrections[key] = {"to": to, "note": note, "pack": pid}
    for key, entries in seen_case.items():
        targets = {e[1] for e in entries}
        if len(targets) > 1:
            bundle.conflicts.append({"type": "casing", "key": key,
                                     "values": [{"pack": e[0], "value": e[1]} for e in entries]})
        else:
            bundle.casing[key] = entries[0][1]
    for key, entries in seen_gloss.items():
        targets = {e[1] for e in entries}
        if len(targets) > 1:
            bundle.conflicts.append({"type": "glosses", "key": key,
                                     "values": [{"pack": e[0], "value": e[1]} for e in entries]})
        else:
            bundle.glosses[key] = entries[0][1]
    general = all_packs["general"]
    bundle.compounds = dict(general["compounds"])
    bundle.compound_fixups = dict(general["compound_fixups"])
    bundle.compact_units = list(general.get("compact_units", []))
    bundle.titles = dict(general["titles"])
    bundle.title_aliases = dict(general.get("title_aliases", {}))
    bundle.game_cues = list(general["game_cues"])
    bundle.film_cues = list(general["film_cues"])
    bundle.title_tool_blacklist = list(general["title_tool_blacklist"])
    return bundle


def apply_glossary(bundle: PackBundle, glossary: dict | None) -> PackBundle:
    if not glossary:
        return bundle
    rejected = {(item["from"].lower(), item["to"].lower()) for item in glossary.get("rejected", [])}
    if rejected:
        for key in list(bundle.corrections):
            meta = bundle.corrections[key]
            if (key.lower(), meta["to"].lower()) in rejected:
                del bundle.corrections[key]
        for key in list(bundle.contextual):
            bundle.contextual[key] = [alt for alt in bundle.contextual[key] if (key.lower(), alt["to"].lower()) not in rejected]
            if not bundle.contextual[key]:
                del bundle.contextual[key]
    for key, zh in glossary.get("glosses", {}).items():
        bundle.glosses[key] = zh
    return bundle


def lookup_terms(terms: list[str], bundle: PackBundle, mode: str = "auto", rejected: list[dict] | None = None) -> list[dict]:
    rejected_set = {(i["from"].lower(), i["to"].lower()) for i in (rejected or [])}
    sorted_terms = sorted(bundle.corrections.items(), key=lambda item: -len(item[0]))
    known_correct = {normalize_term(item) for item in bundle.known_correct}
    results = []
    for term in terms:
        resolved = term
        matches = []
        for asr_text, meta in sorted_terms:
            if (asr_text.lower(), meta["to"].lower()) in rejected_set:
                continue
            replaced = try_replace(resolved, asr_text, meta["to"], mode)
            if replaced is not None and replaced[0] != resolved:
                matches.append({"asr": asr_text, "correct": meta["to"], "pack": meta["pack"], "note": meta.get("note", "")})
                resolved = replaced[0]
        status = "asr_match" if matches else ("known_correct" if normalize_term(term) in known_correct else "unmatched")
        result = {"term": term, "status": status, "matches": matches, "resolved": resolved}
        contextual_matches = []
        for asr_text, alternatives in bundle.contextual.items():
            for alternative in alternatives:
                if (asr_text.lower(), alternative["to"].lower()) in rejected_set:
                    continue
                if try_replace(term, asr_text, alternative["to"], mode) is not None:
                    entry = {"asr": asr_text, "correct": alternative["to"], "pack": alternative.get("pack", ""),
                             "note": alternative.get("note", "")}
                    if entry not in contextual_matches:
                        contextual_matches.append(entry)
        if contextual_matches:
            result["contextual_matches"] = contextual_matches
        if normalize_term(term) in {normalize_term(k) for k in bundle.glosses}:
            for key, zh in bundle.glosses.items():
                if normalize_term(key) == normalize_term(term):
                    result["gloss"] = {"term": key, "zh": zh}
                    break
        results.append(result)
    return results


def _build_kw_pattern(kw: str) -> re.Pattern | None:
    if has_cjk(kw):
        return None
    stripped = kw.strip()
    if not stripped:
        return None
    if " " in stripped:
        tokens = stripped.split()
        has_short = any(len(t) <= 3 and t.isalpha() for t in tokens)
        inner = r"\s+".join(re.escape(t) for t in tokens)
        if has_short:
            return re.compile(r"(?<![A-Za-z0-9])" + inner + r"(?![A-Za-z0-9])", re.IGNORECASE)
        return re.compile(r"\b" + inner + r"\b", re.IGNORECASE)
    if len(stripped) <= 3 and stripped.isalpha():
        return re.compile(r"(?<![A-Za-z])" + re.escape(stripped) + r"(?![A-Za-z])", re.IGNORECASE)
    if re.match(r"^[A-Za-z0-9]+$", stripped):
        return re.compile(r"\b" + re.escape(stripped) + r"\b", re.IGNORECASE)
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(stripped) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def score_packs(texts: list[str], all_packs: dict[str, dict]) -> dict[str, int]:
    scores, compiled = {}, {}
    for pid, pack in all_packs.items():
        if pid == "general":
            continue
        scores[pid] = 0
        compiled[pid] = [(kw, _build_kw_pattern(kw)) for kw in pack["keywords"]]
    for text in texts:
        lowered = text.lower()
        for pid, kw_pats in compiled.items():
            for kw, pat in kw_pats:
                if pat is None:
                    if kw.lower() in lowered:
                        scores[pid] += 1
                elif pat.search(text):
                    scores[pid] += 1
    return scores


def keyword_matches(texts: list[str], all_packs: dict[str, dict]) -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}
    for pid, pack in all_packs.items():
        if pid == "general":
            continue
        found = []
        compiled = [(kw, _build_kw_pattern(kw)) for kw in pack["keywords"]]
        for kw, pat in compiled:
            count = 0
            for text in texts:
                if pat is None:
                    count += text.lower().count(kw.lower())
                else:
                    count += len(pat.findall(text))
            if count:
                found.append({"keyword": kw, "count": count})
        if found:
            result[pid] = found
    return result


def suggest_packs(scores: dict[str, int]) -> list[str]:
    return [pid for _, pid in sorted(((score, pid) for pid, score in scores.items() if score > 0), key=lambda x: (-x[0], x[1]))]
