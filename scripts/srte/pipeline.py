"""Deterministic SRT enhancement pipeline and confidence attribution."""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field

from .matching import has_cjk, try_replace
from .packs import PackBundle
from .srt_io import Cue, SrtError

# confidence key -> (score, reason)
CONFIDENCE_TABLE: dict[str, tuple[int, str]] = {
    "table_exact": (100, "对照表精确匹配"),
    "override_exact": (100, "用户覆盖精确匹配"),
    "table_casefold": (90, "对照表大小写折叠"),
    "override_casefold": (90, "用户覆盖大小写折叠"),
    "table_normalized": (85, "对照表归一化匹配"),
    "override_normalized": (85, "用户覆盖归一化匹配"),
    "table_cjk_context": (80, "中文词表上下文匹配"),
    "ratio_regex": (90, "比例格式正则"),
    "de_de_pattern": (85, "的得地正则模式"),
    "defiller_exact": (95, "口癖精确去除"),
    "defiller_context": (80, "口癖上下文去除"),
    "stutter_fix": (80, "结巴重复合并"),
    "spacing_rule": (95, "混排空格规则"),
    "capitalization_rule": (95, "大小写标准"),
    "depunct_rule": (90, "标点清理"),
    "hotkey_rule": (95, "快捷键标准化"),
    "web_authoritative": (90, "联网权威源确认"),
    "web_ambiguous": (70, "联网结果有歧义"),
    "homophone_context": (75, "同音/漏字上下文推断"),
    "ai_context_guess": (55, "AI 上下文猜测"),
    "annotation_rule": (80, "术语括注"),
    "title_known": (85, "已知作品名标注"),
    "title_cue": (75, "上下文线索标注"),
    "title_web_verified": (85, "联网核实官方作品名"),
}
AUTO_KEYS = {"table_exact", "override_exact", "spacing_rule", "capitalization_rule",
             "depunct_rule", "hotkey_rule", "ratio_regex", "defiller_exact"}
RULE_ALLOWED_KEYS = {
    "defiller_exact": {"defiller_exact"},
    "defiller_context": {"defiller_context"},
    "stutter_fix": {"stutter_fix"},
    "de_de": {"de_de_pattern"},
    "ratio_format": {"ratio_regex"},
    "terminology": {"table_exact", "table_casefold", "table_normalized", "table_cjk_context",
                    "override_exact", "override_casefold", "override_normalized",
                    "web_authoritative", "web_ambiguous"},
    "spacing": {"spacing_rule"},
    "capitalization": {"capitalization_rule"},
    "title_marking": {"title_known", "title_cue"},
    "depunct": {"depunct_rule"},
    "hotkeys": {"hotkey_rule"},
    "annotation": {"annotation_rule"},
    "ai_edit": {"homophone_context", "ai_context_guess"},
    "ai_annotation": {"annotation_rule"},
    "ai_title": {"title_web_verified"},
}


def is_auto_key(key: str) -> bool:
    return key in AUTO_KEYS


def confidence_label(score: int) -> str:
    if score >= 90:
        return "high"
    if score >= 70:
        return "medium"
    if score >= 50:
        return "low"
    return "skip"


class PlanError(SrtError):
    pass


DEFAULT_FILLER_WORDS = ["啊", "哦", "嗯", "呃", "哎", "噢", "唔", "欸", "嘿", "嘛", "吧", "呢", "啦", "哈", "哟", "喔"]
DEFAULT_DISCOURSE_MARKERS = ["也就是说", "说白了", "这边的话", "对吧", "好吧", "然后", "那么", "所以", "但是", "不过"]
ENGINE_DEFAULTS = {"filler_words": DEFAULT_FILLER_WORDS, "discourse_markers": DEFAULT_DISCOURSE_MARKERS,
                   "punctuation_preserve": ["《》", "`", "$"], "dot_preserve": True}
HIGH_FILLERS = {"嗯", "呃", "噢", "唔", "欸", "哎", "嘿"}
MEDIUM_FILLERS = {"啊", "哦", "啦", "哈", "哟", "喔"}
MODAL_KEEP = {"吧", "吗", "嘛", "呢"}
TAIL_PROTECT = ["好吧", "是吧", "对吧", "怎么办呢", "是啊", "知道吗", "哎呀", "哎哟", "哎呦", "嘿嘿", "嗯哼", "噢耶"]
STUTTER_PATTERN = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf])\1{2,}")
STUTTER_CJK_WORD_PATTERN = re.compile(r"([\u4e00-\u9fff])(?:\s*\1){2,}")
STUTTER_WORD_PATTERN = re.compile(r"\b([A-Za-z]+)(\s+\1\b){2,}", re.IGNORECASE)


def _cjk_char(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf"


def _protect_context(text: str, config: dict) -> tuple[str, dict]:
    markers = config.get("discourse_markers", DEFAULT_DISCOURSE_MARKERS)
    pool = list(dict.fromkeys(list(markers) + TAIL_PROTECT))
    mapping = {}
    for idx, phrase in enumerate(sorted(pool, key=len, reverse=True)):
        if phrase and phrase in text:
            ph = f"\x00PDEF_{idx}\x00"
            mapping[ph] = phrase
            text = text.replace(phrase, ph)
    return text, mapping


def defiller_exact_line(text: str, config: dict | None = None) -> str:
    config = config or {}
    original = text
    text, mapping = _protect_context(text, config)
    for filler in HIGH_FILLERS:
        while text.startswith(filler):
            text = text[len(filler):].lstrip()
        text = re.sub(rf"(?<![\u4e00-\u9fff\u3400-\u4dbf]){re.escape(filler)}(?![\u4e00-\u9fff\u3400-\u4dbf])", "", text)
    for ph, phrase in mapping.items():
        text = text.replace(ph, phrase)
    text = re.sub(r" {2,}", " ", text).strip()
    return text if text else original.strip()


def defiller_context_line(text: str, config: dict | None = None) -> str:
    config = config or {}
    original = text
    text, mapping = _protect_context(text, config)
    for filler in MEDIUM_FILLERS:
        if filler not in text:
            continue
        while text.startswith(filler):
            text = text[len(filler):].lstrip()
        while text.endswith(filler) and len(text) > len(filler):
            text = text[:-len(filler)].rstrip()
        text = re.sub(rf"(?<=[\u4e00-\u9fff]){re.escape(filler)}(?=[\u4e00-\u9fff])", "", text)
        text = re.sub(rf"{re.escape(filler)}(?=[，。！？；,;!?])", "", text)
        text = re.sub(rf"(?<=[，。！？；]){re.escape(filler)}", "", text)
        text = re.sub(rf"\s+{re.escape(filler)}\s+", " ", text)
    for ph, phrase in mapping.items():
        text = text.replace(ph, phrase)
    text = re.sub(r" {2,}", " ", text).strip()
    return text if text else original.strip()


def stutter_fix_line(text: str) -> str:
    original = text
    text = STUTTER_PATTERN.sub(r"\1", text)
    text = STUTTER_WORD_PATTERN.sub(r"\1", text)
    text = STUTTER_CJK_WORD_PATTERN.sub(r"\1", text)
    return text if text else original


_DE_VERBS = ("用做说看学教练干跑吃喝玩写画唱打走飞游读讲演住睡站坐放拿给改修管等找换选办算买卖"
             "养种建造开关停搞弄整拉推提举背带抓贴挂摆装按压涂擦洗刷生长发变来去倒想答问考试评")
DE_DE_PATTERNS = [
    (r"\b变得", "变得"), (r"\b懂得", "懂得"), (r"\b觉得", "觉得"), (r"\b记得", "记得"),
    (r"\b显得", "显得"), (r"\b值得", "值得"), (r"\b免得", "免得"), (r"\b取得", "取得"),
    (r"\b获得", "获得"), (r"\b认得", "认得"),
    (r"([" + _DE_VERBS + r"]{1,2})的(比较|越来越|有点|有些|更|更加|更为|越发|十分|极其)", r"\1得\2"),
    (r"([" + _DE_VERBS + r"]+)的(要命|不行|够呛|不得了|很[好快多慢对错早晚久长短大小高矮宽厚深浅轻重难易])", r"\1得\2"),
    (r"(更好|慢慢|快速|认真|反复|不断|持续|自动|逐渐|逐步|陆续|相继|悄悄|默默|故意|特意|拼命|使劲|大力|全力|狠狠|轻轻|稍稍|"
     r"随便|随意|任意|强行|干脆|一直|不停|直接|间接|主动|被动|积极|消极|共同|一起|统一|单独|独立)的"
     r"(?=去|来|做|进行|给予|予以|加以|做出|开展|实施|说|讲|谈|写|画|看|听|用|玩|学|教|练|处理|解决|完成|安排|准备|考虑|"
     r"讨论|研究|分析|比较|选择|决定|使用|利用|应用|回答|解释|介绍|说明|表达|描述|演示|操作|制作|创造|创建|开发|设计|执行)", r"\1地"),
]


def de_de_line(text: str) -> str:
    for pattern, replacement in DE_DE_PATTERNS:
        text = re.sub(pattern, replacement, text)
    return text


RATIO_PATTERN = re.compile(r"(?<!这|比|百|占|对|无|可|相|类|综|总|合|加|减|乘|除)(\d+)\s*比\s*(\d+)"
                           r"(?!例|分|重|赛|武|试|拼|项|类|量|较|喻|如|方|准)")


def ratio_line(text: str) -> str:
    return RATIO_PATTERN.sub(r"\1:\2", text)


def build_entries(bundle: PackBundle, user_overrides=None, web_overrides=None, personal_terms=None) -> list[dict]:
    merged: dict[str, dict] = {}
    for key, meta in bundle.corrections.items():
        merged[key] = {"asr": key, "to": meta["to"], "note": meta.get("note", ""), "kind": "table",
                       "source_label": meta["pack"], "all_languages": False}
    def add(mapping, kind, label):
        for key, value in (mapping or {}).items():
            to = value["to"] if isinstance(value, dict) else value
            note = value.get("note", "") if isinstance(value, dict) else ""
            for existing in list(merged):
                if existing.lower() == key.lower():
                    del merged[existing]
            merged[key] = {"asr": key, "to": to, "note": note, "kind": kind,
                           "source_label": label, "all_languages": True}
    add(web_overrides, "web", "web")
    add(user_overrides, "override", "override")
    add(personal_terms, "override", "personal")
    entries = list(merged.values())
    entries.sort(key=lambda e: (-len(e["asr"]), e["asr"]))
    return entries


_SCORE_KEY = {
    "table": {"exact": "table_exact", "casefold": "table_casefold", "normalized": "table_normalized"},
    "override": {"exact": "override_exact", "casefold": "override_casefold", "normalized": "override_normalized"},
    "web": {"exact": "web_authoritative", "casefold": "web_authoritative", "normalized": "web_authoritative"},
}


def terminology_line(text: str, entries: list[dict], match_mode: str = "auto") -> tuple[str, list[dict]]:
    applied = []
    cjk = has_cjk(text)
    for entry in entries:
        if not cjk and not entry["all_languages"]:
            continue
        if entry["asr"].lower() == entry["to"].lower():
            continue
        result = try_replace(text, entry["asr"], entry["to"], match_mode)
        if result is None:
            continue
        new_text, level = result
        if new_text == text:
            continue
        key = _SCORE_KEY[entry["kind"]][level]
        if entry["kind"] == "table" and has_cjk(entry["asr"]):
            key = "table_cjk_context"
        score, reason = CONFIDENCE_TABLE[key]
        applied.append({"asr": entry["asr"], "to": entry["to"], "level": level, "kind": entry["kind"],
                        "source": entry["source_label"], "note": entry.get("note", ""),
                        "score": score, "reason": reason, "confidence_key": key})
        text = new_text
    return text, applied


def apply_spacing_line(line: str, bundle: PackBundle | None = None) -> str:
    compounds = dict(bundle.compounds) if bundle else {}
    fixups = dict(bundle.compound_fixups) if bundle else {}
    units = bundle.compact_units if bundle and bundle.compact_units else ["GB", "MB", "KB", "TB", "%", "fps", "px"]
    unit_pat = "|".join(re.escape(u) for u in sorted(units, key=len, reverse=True))
    compact = re.compile(rf"(\d+)\s*({unit_pat})")
    mapping = {}
    patterns = [
        (re.compile(r"`[^`]+`"), "__CODE__"),
        (re.compile(r"(?<![A-Za-z0-9])(?:[Cc]trl|[Cc]md|[Cc]ommand|[Aa]lt|[Oo]pt(?:ion)?|[Ss]hift)(?:\s*\+\s*[A-Za-z0-9]+){1,3}(?![A-Za-z0-9])"), "__HOTKEY__"),
        (re.compile(r"\$[^$]+?\$"), "__MATH__"),
        (re.compile(r"https?://[^\s,;:!?）)\"']+"), "__URL__"),
        (re.compile(r"/[^\s,;:!?）)\"']+(?=[\s,;:!?）)\"']|$)"), "__PATH__"),
        (re.compile(r"[A-Za-z]:\\[^\s,;:!?）)\"']+"), "__WPATH__"),
        (re.compile(r"(?<![A-Za-z0-9_])[pP](?:Cube|Sphere|Cylinder|Cone|Torus|Plane|Prism|Pipe)\d+(?![A-Za-z0-9_])"), "__MAYA_OBJ__"),
    ]
    vals = sorted({v for v in compounds.values() if v}, key=len, reverse=True)
    if vals:
        patterns.append((re.compile(r"\b(?:" + "|".join(re.escape(v) for v in vals) + r")\b"), "__COMPOUND__"))
    if bundle:
        title_terms = sorted(set(bundle.titles) | set(getattr(bundle, "title_aliases", {})),
                             key=len, reverse=True)
        if title_terms:
            patterns.append((re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(re.escape(t) for t in title_terms)
                                        + r")(?![A-Za-z0-9])"), "__TITLE__"))
    text = line.rstrip("\n")
    for idx, (pattern, tag) in enumerate(patterns):
        counter = [0]
        def repl(m, tag=tag, idx=idx, counter=counter):
            ph = f"{tag}_{idx}_{counter[0]}_"
            counter[0] += 1
            mapping[ph] = m.group(0)
            return ph
        text = pattern.sub(repl, text)
    result = []
    prev_han = prev_latin = prev_digit = prev_script = prev_pct = False
    for ch in text:
        cur_han = _cjk_char(ch)
        cur_latin = ("a" <= ch <= "z") or ("A" <= ch <= "Z")
        cur_digit = "0" <= ch <= "9"
        cur_script = False
        if not (cur_han or cur_latin or cur_digit):
            cat = unicodedata.category(ch)
            cur_script = cat in ("Lu", "Ll", "Lt", "Lm", "Lo", "Sm")
        if prev_han and (cur_latin or cur_digit or cur_script): result.append(" ")
        elif prev_latin and (cur_han or cur_script): result.append(" ")
        elif prev_digit and (cur_han or cur_script): result.append(" ")
        elif prev_script and (cur_han or cur_latin or cur_digit): result.append(" ")
        elif prev_han and ch == "%": result.append(" ")
        elif prev_pct and cur_han: result.append(" ")
        result.append(ch)
        prev_han, prev_latin, prev_digit, prev_script, prev_pct = cur_han, cur_latin, cur_digit, cur_script, ch == "%"
    text = "".join(result)
    text = re.sub(r"(?<=[\u4e00-\u9fff\u3400-\u4dbf])\s+(?=[\u4e00-\u9fff\u3400-\u4dbf])", "", text)
    text = compact.sub(r"\1\2", text)
    for src, dst in fixups.items():
        text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(src) + r"(?![A-Za-z0-9])", dst, text)
    for ph, orig in mapping.items():
        text = text.replace(ph, orig)
    return text


def apply_spacing(line: str) -> str:
    from .packs import merge_packs
    return apply_spacing_line(line, merge_packs(["general"]))


def _case_pattern(terms: dict[str, str]):
    if not terms:
        return None
    keys = sorted(terms, key=len, reverse=True)
    return re.compile("|".join(r"\b" + re.escape(t) + r"\b" for t in keys), re.IGNORECASE | re.ASCII)


def capitalization_line(text: str, table_casing: dict[str, str], overrides: dict[str, str] | None = None) -> tuple[str, bool]:
    overrides = overrides or {}
    if has_cjk(text):
        combined = dict(table_casing)
        for k, v in overrides.items():
            combined[k.lower()] = v
        pattern = _case_pattern(combined)
        if pattern:
            new = pattern.sub(lambda m: combined[m.group(0).lower()], text)
            return new, new != text
        return text, False
    ov = {k.lower(): v for k, v in overrides.items()}
    pattern = _case_pattern(ov)
    if pattern:
        new = pattern.sub(lambda m: ov[m.group(0).lower()], text)
        return new, new != text
    return text, False


CJK_RANGES = r"\u4e00-\u9fff\u3400-\u4dbf\uff00-\uffef\u3000-\u303f"
PUNCT = r"[\u3000-\u303f\uff00-\uffef!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~]+"


def depunct_line(text: str, config: dict | None = None) -> str:
    config = config or {}
    preserve = config.get("punctuation_preserve", ENGINE_DEFAULTS["punctuation_preserve"])
    dot_preserve = config.get("dot_preserve", True)
    if not text:
        return text
    text = re.sub(r"(\d):(\d)", r"\1PROTECTCOLON\2", text)
    if dot_preserve:
        text = re.sub(r"(\d)\.(\d)", r"\1PROTECTDOT\2", text)
    text = re.sub(r"(\d)%", r"\1PROTECTPCT", text)
    text = re.sub(r"(\w)\+\+", r"\1PROTECTPLUS", text)
    protected = []
    for i, p in enumerate(preserve):
        if len(p) == 2:
            ph = f"\x00PROTECT_PAIR_{i}\x00"
            def save(m, ph=ph):
                protected.append((ph, m.group(0)))
                return ph
            text = re.sub(re.escape(p[0]) + r".*?" + re.escape(p[1]), save, text)
        elif p == "`":
            ph = f"\x00PROTECT_CODE_{i}\x00"
            def save_code(m, ph=ph):
                protected.append((ph, m.group(0)))
                return ph
            text = re.sub(r"`[^`]+`", save_code, text)
    dot_re = re.compile(rf"(?<=[{CJK_RANGES}])\.|\.(?=[{CJK_RANGES}])")
    text = re.sub(rf"([{CJK_RANGES}])({PUNCT})", r"\1 ", text)
    text = re.sub(rf"(?<![0-9])({PUNCT})([{CJK_RANGES}])", r" \2", text)
    if re.search(r"[\u4e00-\u9fff]", text):
        text = re.sub(r"[\u3000-\u303f\uff00-\uffef]", " ", text)
    if dot_preserve:
        text = dot_re.sub(" ", text)
    stripped = re.sub(r"[。！？，、；：…～]+$", "", text)
    if stripped.strip():
        text = stripped
    if re.search(r"[\u4e00-\u9fff]", text):
        stripped = re.sub(r"^[，。！？、；：,.!?;:…～]+|[，。！？、；：,.!?;:…～]+$", "", text)
        if stripped.strip():
            text = stripped
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"([\u4e00-\u9fff\u3400-\u4dbf])([A-Za-z])", r"\1 \2", text)
    text = re.sub(r"([A-Za-z])([\u4e00-\u9fff\u3400-\u4dbf])", r"\1 \2", text)
    text = text.replace("PROTECTCOLON", ":").replace("PROTECTDOT", ".").replace("PROTECTPCT", "%").replace("PROTECTPLUS", "++")
    for ph, orig in protected:
        text = text.replace(ph, orig)
    return text.strip()


HOTKEY_PATTERNS = [
    (r"\b[Cc]trl\s*[\+\-]?\s*[Ss]hift\s*[\+\-]?\s*([A-Za-z])\b", lambda m: "Ctrl+Shift+" + m.group(1).upper()),
    (r"\b[Cc]ommand\s*[\+\-]?\s*[Ss]hift\s*[\+\-]?\s*([A-Za-z])\b", lambda m: "Command+Shift+" + m.group(1).upper()),
    (r"\b[Cc]trl\s*[\+\-]?\s*([A-Za-z])\b", lambda m: "Ctrl+" + m.group(1).upper()),
    (r"\b[Cc]ommand\s*[\+\-]?\s*([A-Za-z])\b", lambda m: "Command+" + m.group(1).upper()),
    (r"\b[Cc]ontrol\s*[\+\-]?\s*([A-Za-z])\b", lambda m: "Ctrl+" + m.group(1).upper()),
]


def hotkeys_line(text: str) -> str:
    for pattern, replacement in HOTKEY_PATTERNS:
        text = re.sub(pattern, replacement, text)
    return text


def title_mark_line(text: str, bundle: PackBundle | None) -> tuple[str, list[str]]:
    if bundle is None or not bundle.titles:
        return text, []
    lower = text.lower()
    has_cue = any(c.lower() in lower for c in list(bundle.game_cues) + list(bundle.film_cues))
    marked = []
    for title, marked_form in sorted(bundle.titles.items(), key=lambda x: -len(x[0])):
        if any(tool.lower() in title.lower() for tool in bundle.title_tool_blacklist):
            continue
        if title not in text:
            continue
        if len(title) < 3 and not has_cue:
            continue
        pattern = re.compile(r"(?<!《)(?<![A-Za-z0-9])" + re.escape(title) + r"(?![A-Za-z0-9])(?!》)(?!\()")
        if pattern.search(text):
            text = pattern.sub(lambda _m, mf=marked_form: mf, text)
            marked.append(marked_form)
    return text, marked


def annotation_line(text: str, glosses: dict[str, str]) -> tuple[str, list[dict]]:
    if not glosses:
        return text, []
    # protect inline code, math, URLs and paths
    mapping = {}
    def protect(pattern, tag):
        nonlocal text
        def repl(m):
            ph = f"\x00{tag}{len(mapping)}\x00"
            mapping[ph] = m.group(0)
            return ph
        text = re.sub(pattern, repl, text)
    protect(r"`[^`]+`", "ANN_CODE_")
    protect(r"\$[^$]+?\$", "ANN_MATH_")
    protect(r"https?://[^\s,;:!?）)\"']+", "ANN_URL_")
    protect(r"[A-Za-z]:\\[^\s,;:!?）)\"']+", "ANN_PATH_")
    applied = []
    for term, zh in sorted(glosses.items(), key=lambda kv: -len(kv[0])):
        if not re.search(r"[A-Za-z]", term):
            continue
        pat = re.compile(r"(?<![A-Za-z0-9])(" + re.escape(term) + r")(?![A-Za-z0-9])(?!\s*[（(])", re.IGNORECASE)
        def repl(m, term=term, zh=zh):
            applied.append({"term": term, "matched": m.group(1), "zh": zh})
            return f"{m.group(1)}({zh})"
        text = pat.sub(repl, text)
    for ph, orig in mapping.items():
        text = text.replace(ph, orig)
    return text, applied


@dataclass
class PipelineContext:
    bundle: PackBundle | None = None
    entries: list[dict] = field(default_factory=list)
    casing_overrides: dict[str, str] = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    match_mode: str = "auto"
    mixed_typesetting: bool = True
    title_marking: bool = True
    terminology_annotation: bool = False


@dataclass
class CueResult:
    position: int
    cue: Cue
    original: str
    final: str
    snapshots: list[dict] = field(default_factory=list)


def _line_step(text: str, fn) -> tuple[str, bool]:
    lines = text.split("\n"); changed = False; out = []
    for line in lines:
        new_line = fn(line)
        if new_line != line:
            changed = True
        out.append(new_line)
    return "\n".join(out), changed


def _snap(rule: str, key: str, source: str, before: str, after: str, details=None) -> dict:
    score, reason = CONFIDENCE_TABLE[key]
    return {"rule": rule, "confidence_key": key, "score": score, "reason": reason,
            "source": source, "before_text": before, "after_text": after, "details": details or []}


def _terminology_text(text: str, entries: list[dict], match_mode: str) -> tuple[str, list[dict]]:
    out = []; applied = []
    for line in text.split("\n"):
        new_line, hits = terminology_line(line, entries, match_mode)
        out.append(new_line); applied.extend(hits)
    return "\n".join(out), applied


def run_pipeline(cues: list[Cue], ctx: PipelineContext) -> list[CueResult]:
    cfg = {**ENGINE_DEFAULTS, **ctx.config}
    results = []
    for pos, cue in enumerate(cues, 1):
        original = cue.text
        text = original
        snaps = []
        def add(s): snaps.append(s)
        # defiller tiers
        new, ch = _line_step(text, lambda l: defiller_exact_line(l, cfg))
        if ch: add(_snap("defiller_exact", "defiller_exact", "defiller_exact", text, new)); text = new
        new, ch = _line_step(text, lambda l: defiller_context_line(l, cfg))
        if ch: add(_snap("defiller_context", "defiller_context", "defiller_context", text, new)); text = new
        new, ch = _line_step(text, stutter_fix_line)
        if ch: add(_snap("stutter_fix", "stutter_fix", "stutter_fix", text, new)); text = new
        new, ch = _line_step(text, de_de_line)
        if ch: add(_snap("de_de", "de_de_pattern", "de_de", text, new)); text = new
        new, ch = _line_step(text, ratio_line)
        if ch: add(_snap("ratio_format", "ratio_regex", "ratio_format", text, new)); text = new
        # terminology pass 1
        new, applied = _terminology_text(text, ctx.entries, ctx.match_mode)
        if new != text and applied:
            low = min(applied, key=lambda x: x["score"])
            src = "; ".join(f"{a['source']}: {a['asr']}->{a['to']}" for a in applied)
            add(_snap("terminology", low["confidence_key"], src, text, new, applied)); text = new
        # spacing
        if ctx.mixed_typesetting:
            new, ch = _line_step(text, lambda l: apply_spacing_line(l, ctx.bundle))
            if ch: add(_snap("spacing", "spacing_rule", "spacing", text, new)); text = new
        # capitalization
        table_casing = ctx.bundle.casing if ctx.bundle else {}
        new, ch = _line_step(text, lambda l: capitalization_line(l, table_casing, ctx.casing_overrides)[0])
        if ch: add(_snap("capitalization", "capitalization_rule", "capitalization", text, new)); text = new
        # terminology pass 2
        new, applied = _terminology_text(text, ctx.entries, ctx.match_mode)
        if new != text and applied:
            low = min(applied, key=lambda x: x["score"])
            src = "; ".join(f"{a['source']}: {a['asr']}->{a['to']}" for a in applied)
            add(_snap("terminology", low["confidence_key"], src, text, new, applied)); text = new
        # title marking before cleanup
        if ctx.title_marking:
            marked_all = []
            new_lines = []
            for line in text.split("\n"):
                nl, marked = title_mark_line(line, ctx.bundle)
                new_lines.append(nl); marked_all.extend(marked)
            new = "\n".join(new_lines)
            if new != text:
                add(_snap("title_marking", "title_known", "title:" + ",".join(marked_all), text, new, [{"marked": marked_all}])); text = new
        # cleanup
        new, ch = _line_step(text, lambda l: depunct_line(l, cfg))
        if ch: add(_snap("depunct", "depunct_rule", "depunct", text, new)); text = new
        new, ch = _line_step(text, hotkeys_line)
        if ch: add(_snap("hotkeys", "hotkey_rule", "hotkeys", text, new)); text = new
        # annotation after cleanup
        if ctx.terminology_annotation and ctx.bundle is not None and ctx.bundle.glosses:
            ann = []
            new_lines = []
            for line in text.split("\n"):
                nl, hits = annotation_line(line, ctx.bundle.glosses)
                new_lines.append(nl); ann.extend(hits)
            new = "\n".join(new_lines)
            if new != text:
                add(_snap("annotation", "annotation_rule", "annotation", text, new, ann)); text = new
        results.append(CueResult(pos, cue, original, text, snaps))
    return results


def apply_ai_edits(results: list[CueResult], edits: list[dict], terminology_annotation: bool = False) -> None:
    if edits is None:
        return
    if not isinstance(edits, list):
        raise PlanError("INVALID_AI_EDITS", "ai edits must be a JSON array")
    for edit in edits:
        if not isinstance(edit, dict):
            raise PlanError("INVALID_AI_EDITS", "each ai edit must be an object")
        allowed = {"cue", "from", "to", "type", "reason", "confidence"}
        unknown = set(edit) - allowed
        if unknown:
            raise PlanError("INVALID_AI_EDITS", f"unknown ai edit field(s): {', '.join(sorted(unknown))}")
        cue_no, frm, to = edit.get("cue"), edit.get("from"), edit.get("to")
        etype = edit.get("type", "asr_correction")
        key = edit.get("confidence", "ai_context_guess")
        reason = edit.get("reason", "")
        if not isinstance(cue_no, int) or not isinstance(frm, str) or not frm or not isinstance(to, str) or not to:
            raise PlanError("INVALID_AI_EDITS", "ai edit needs integer cue and non-empty from/to")
        if etype not in ("asr_correction", "annotation", "title_mark"):
            raise PlanError("INVALID_AI_EDITS", f"unsupported ai edit type: {etype}")
        if etype == "asr_correction":
            if key not in ("homophone_context", "ai_context_guess"):
                raise PlanError("INVALID_AI_EDITS", f"asr_correction confidence not allowed: {key}")
        elif etype == "annotation":
            if not terminology_annotation:
                raise PlanError("INVALID_AI_EDITS", "terminology annotation is disabled")
            if key != "annotation_rule":
                raise PlanError("INVALID_AI_EDITS", "annotation confidence must be annotation_rule")
            if not isinstance(reason, str) or not reason.strip():
                raise PlanError("INVALID_AI_EDITS", "annotation requires a verification reason")
            if not re.search(r"[A-Za-z]", frm) or re.search(r"[\u4e00-\u9fff]", frm):
                raise PlanError("INVALID_AI_EDITS", "annotation source must be an English term")
            rest = to[len(frm):] if to.startswith(frm) else None
            if rest is None or not re.fullmatch(r"\(([^()]*[\u4e00-\u9fff][^()]*)\)", rest):
                raise PlanError("INVALID_AI_EDITS", "annotation target must be term followed by (中文释义)")
        else:
            if key != "title_web_verified":
                raise PlanError("INVALID_AI_EDITS", "title_mark confidence must be title_web_verified")
            if not isinstance(reason, str) or not reason.strip():
                raise PlanError("INVALID_AI_EDITS", "title_mark requires a web verification reason/source")
            if "《" in frm or "》" in frm:
                raise PlanError("INVALID_AI_EDITS", "title_mark source must not already contain book-title marks")
            if not re.fullmatch(r"《[^《》]+》", to):
                raise PlanError("INVALID_AI_EDITS", "title_mark target must be a single 《official title》")
        if frm == to:
            raise PlanError("INVALID_AI_EDITS", "ai edit from/to must differ")
        matches = [r for r in results if r.cue.index == cue_no]
        if not matches:
            raise PlanError("INVALID_AI_EDITS", f"cue {cue_no} not found")
        result = matches[0]
        if frm not in result.final:
            raise PlanError("INVALID_AI_EDITS", f"cue {cue_no}: {frm!r} not found in current cue text")
        old = result.final
        new = old.replace(frm, to, 1)
        score, default_reason = CONFIDENCE_TABLE[key]
        result.final = new
        result.snapshots.append({
            "rule": "ai_annotation" if etype == "annotation" else ("ai_title" if etype == "title_mark" else "ai_edit"),
            "confidence_key": key, "score": score,
            "reason": reason or default_reason,
            "source": f"ai_edit({etype}): {frm}->{to}",
            "before_text": old, "after_text": new,
            "details": [{"type": etype, "from": frm, "to": to, "confidence_key": key, "reason": reason or default_reason}],
        })


def _attribute(before: str, after: str, snapshots: list[dict]) -> dict:
    if not snapshots:
        return {"rule": "pipeline", "confidence_key": "table_exact", "score": 100, "reason": "pipeline", "source": "pipeline", "details": []}
    old_core, new_core = before.strip(), after.strip()
    best, best_score = None, -1
    for snap in snapshots:
        b, a = snap["before_text"], snap["after_text"]
        s = 0
        if old_core and old_core in b and old_core not in a: s += len(old_core) * 2
        if new_core and new_core in a and new_core not in b: s += len(new_core) * 2
        if before and before in b and before not in a: s += max(1, len(before))
        if after and after in a and after not in b: s += max(1, len(after))
        if not old_core and not new_core and b.replace(" ", "").replace("\t", "") == a.replace(" ", "").replace("\t", ""):
            s += 5
        if s > best_score:
            best_score, best = s, snap
    if best is None or best_score <= 0:
        best = snapshots[-1]
    return {"rule": best["rule"], "confidence_key": best["confidence_key"], "score": best["score"],
            "reason": best["reason"], "source": best["source"], "details": best.get("details", [])}


def build_changes(results: list[CueResult]) -> list[dict]:
    changes = []; next_id = 1
    for result in results:
        if result.original == result.final:
            continue
        matcher = difflib.SequenceMatcher(None, result.original, result.final, autojunk=False)
        raw = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                continue
            before, after = result.original[i1:i2], result.final[j1:j2]
            attr = _attribute(before, after, result.snapshots)
            key = attr["confidence_key"]
            score, _ = CONFIDENCE_TABLE.get(key, (60, ""))
            raw.append({"start": i1, "end": i2, "_j1": j1, "_j2": j2, "before": before, "after": after,
                        "rule": attr["rule"], "source": attr["source"], "reason": attr["reason"],
                        "confidence_key": key, "confidence": score, "level": confidence_label(score),
                        "auto": is_auto_key(key), "details": attr.get("details", []),
                        "_attr": (attr["rule"], attr["source"], key)})
        coalesced = []
        for item in raw:
            if coalesced:
                prev = coalesced[-1]
                gi, gj = item["start"] - prev["end"], item["_j1"] - prev["_j2"]
                if (prev["_attr"] == item["_attr"] and gi == gj and 0 <= gi <= 12
                        and result.original[prev["end"]:item["start"]] == result.final[prev["_j2"]:item["_j1"]]):
                    prev["end"] = item["end"]; prev["_j2"] = item["_j2"]
                    prev["before"] = result.original[prev["start"]:prev["end"]]
                    prev["after"] = result.final[prev["_j1"]:prev["_j2"]]
                    prev["details"] = prev.get("details", []) + item.get("details", [])
                    continue
            coalesced.append(item)
        for item in coalesced:
            item.pop("_j1", None); item.pop("_j2", None); item.pop("_attr", None)
            changes.append({"id": next_id, "cue": result.cue.index, "position": result.position, **item})
            next_id += 1
    return changes


# Compatibility helpers for focused unit tests
def step_defiller(segments: list[dict], config: dict) -> list[dict]:
    for seg in segments:
        text = seg.get("text", "")
        text = defiller_exact_line(text, config)
        text = defiller_context_line(text, config)
        text = stutter_fix_line(text)
        seg["text"] = text
    return segments


def step_depunct(segments: list[dict], config: dict | None = None) -> list[dict]:
    for seg in segments:
        seg["text"] = "\n".join(depunct_line(l, config) for l in seg["text"].split("\n"))
    return segments


def step_hotkeys(segments: list[dict], config: dict | None = None) -> list[dict]:
    for seg in segments:
        seg["text"] = "\n".join(hotkeys_line(l) for l in seg["text"].split("\n"))
    return segments


def step_terminology(segments: list[dict], config: dict, entries=None) -> list[dict]:
    mode = config.get("match_mode", "auto")
    for seg in segments:
        seg["text"] = "\n".join(terminology_line(l, entries or [], mode)[0] for l in seg["text"].split("\n"))
    return segments
