"""Subtitle cue merging/splitting validated against optional word timestamps."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .srt_io import Cue, SrtError

MAX_CUE_WIDTH = 48
MAX_CUE_DURATION_MS = 4800
MAX_SOURCE_SPAN = 2
MIN_BOUNDARY_RETENTION = 0.80
MIN_CUES_FOR_RETENTION = 5


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _display_width(text: str) -> int:
    width = 0
    for ch in text:
        if ch.isspace():
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def _ascii_alnum(ch: str) -> bool:
    return bool(re.match(r"[A-Za-z0-9]", ch))


def fmt_ms(ms: int) -> str:
    h, ms = divmod(max(0, int(ms)), 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_words(path: str) -> list[dict]:
    p = Path(path)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        raise SrtError("INVALID_ARGS", f"cannot read words file: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise SrtError("INVALID_ARGS", f"invalid words JSON: {exc}") from exc
    tokens = []
    if isinstance(data, dict) and isinstance(data.get("words"), list):
        data = data["words"]
    if not isinstance(data, list):
        raise SrtError("INVALID_ARGS", "words JSON must be an array of segments with words")
    for segment in data:
        if not isinstance(segment, dict):
            continue
        words = segment.get("words")
        if isinstance(words, list):
            for w in words:
                if not isinstance(w, dict) or not isinstance(w.get("word"), str):
                    raise SrtError("INVALID_ARGS", "each word entry needs word/start/end")
                try:
                    start = float(w["start"]); end = float(w["end"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise SrtError("INVALID_ARGS", "each word entry needs numeric start/end") from exc
                if end < start:
                    raise SrtError("INVALID_ARGS", "word end precedes start")
                if _norm(w["word"]):
                    tokens.append({"word": w["word"], "start": start, "end": end, "norm": _norm(w["word"])})
    if not tokens:
        raise SrtError("INVALID_ARGS", "words file has no word timestamps")
    return tokens


def _load_proposal(source: str | list | dict) -> dict:
    if isinstance(source, str):
        try:
            data = json.loads(Path(source).read_text(encoding="utf-8"))
        except OSError as exc:
            raise SrtError("INVALID_ARGS", f"cannot read segmentation file: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise SrtError("INVALID_ARGS", f"invalid segmentation JSON: {exc}") from exc
    else:
        data = source
    if not isinstance(data, dict) or data.get("schema") != "srte-segmentation/v1":
        raise SrtError("INVALID_ARGS", "segmentation must use schema 'srte-segmentation/v1'")
    cues = data.get("cues")
    if not isinstance(cues, list) or not cues:
        raise SrtError("INVALID_ARGS", "segmentation needs a non-empty cues array")
    texts = []
    for item in cues:
        if isinstance(item, str):
            text = item
        elif isinstance(item, dict) and isinstance(item.get("text"), str):
            text = item["text"]
        else:
            raise SrtError("INVALID_ARGS", "each segmentation cue needs text")
        if not _norm(text):
            raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", "segmentation cue text is empty")
        texts.append(text)
    return {"schema": "srte-segmentation/v1", "cues": texts}


def _insert_ascii_boundary_spaces(text: str, block_start: int, block_end: int,
                                   source_bounds: list[int], global_norm: str) -> str:
    if not source_bounds:
        return text
    idx_map = [i for i, ch in enumerate(text) if not ch.isspace()]
    for p in sorted(source_bounds):
        if not (block_start < p < block_end):
            continue
        if not (_ascii_alnum(global_norm[p - 1]) and _ascii_alnum(global_norm[p])):
            continue
        off = p - block_start
        if off <= 0 or off >= len(idx_map):
            continue
        left_i, right_i = idx_map[off - 1], idx_map[off]
        if right_i == left_i + 1:
            text = text[:right_i] + " " + text[right_i:]
            idx_map = [i + 1 if i >= right_i else i for i in idx_map]
    return text


def _limit_error(message: str) -> SrtError:
    return SrtError("SEGMENTATION_LIMIT_EXCEEDED", message)


def build_segmented_cues(cues: list[Cue], proposal_source: str | list | dict,
                         words_source: str | None = None) -> tuple[list[Cue], dict]:
    proposal = _load_proposal(proposal_source)
    texts = proposal["cues"]
    orig_norm = "".join(_norm(c.text) for c in cues)
    proposed_norm = "".join(_norm(t) for t in texts)
    if proposed_norm != orig_norm:
        raise SrtError("WORDS_ALIGNMENT_FAILED", "segmentation text does not preserve original text exactly in order")
    # source cue normalized ranges and interior boundaries
    src_ranges = []
    src_bounds = []
    acc = 0
    for i, c in enumerate(cues):
        n = len(_norm(c.text))
        src_ranges.append((acc, acc + n))
        acc += n
        if i < len(cues) - 1:
            src_bounds.append(acc)
    tokens = load_words(words_source) if words_source else None
    new_cues: list[Cue] = []
    blocks = []
    out_bounds = []
    pos = 0
    max_width = 0
    max_duration = 0
    max_span = 0
    if tokens is not None:
        words_norm = "".join(t["norm"] for t in tokens)
        if words_norm != orig_norm:
            raise SrtError("WORDS_ALIGNMENT_FAILED", "words.json text does not match SRT text")
        boundaries = {0}
        acc = 0
        token_end = []
        for t in tokens:
            acc += len(t["norm"])
            boundaries.add(acc)
            token_end.append(acc)
        token_idx = 0
        prev_end_ms = -1
        for i, text in enumerate(texts, 1):
            n = _norm(text)
            start_pos = pos
            end_pos = pos + len(n)
            if end_pos not in boundaries:
                raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", f"cue {i} boundary is not a word boundary")
            while token_idx < len(tokens) and token_end[token_idx] <= start_pos:
                token_idx += 1
            first = token_idx
            while token_idx < len(tokens) and token_end[token_idx] < end_pos:
                token_idx += 1
            last = token_idx
            if last >= len(tokens) or token_end[last] < end_pos:
                raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", f"cue {i} has no word coverage")
            start_ms = int(round(tokens[first]["start"] * 1000))
            end_ms = int(round(tokens[last]["end"] * 1000))
            if end_ms <= start_ms:
                raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", f"cue {i} has non-positive duration")
            if start_ms < prev_end_ms:
                raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", f"cue {i} overlaps previous cue")
            prev_end_ms = end_ms
            text = _insert_ascii_boundary_spaces(text, start_pos, end_pos, src_bounds, orig_norm)
            new_cues.append(Cue(i, str(i), f"{fmt_ms(start_ms)} --> {fmt_ms(end_ms)}", start_ms, end_ms,
                                text.split("\n") if "\n" in text else [text]))
            blocks.append({"cue": i, "text": text, "start_ms": start_ms, "end_ms": end_ms,
                           "word_start": first, "word_end": last + 1})
            max_width = max(max_width, _display_width(text))
            max_duration = max(max_duration, end_ms - start_ms)
            max_span = max(max_span, _source_span(start_pos, end_pos, src_ranges))
            if end_pos < len(orig_norm):
                out_bounds.append(end_pos)
            pos = end_pos
        if pos != len(orig_norm):
            raise SrtError("WORDS_ALIGNMENT_FAILED", "segmentation does not cover all text")
    else:
        orig_cues_norm = [_norm(c.text) for c in cues]
        cursor = 0
        for i, text in enumerate(texts, 1):
            n = _norm(text)
            acc = ""
            start_cursor = cursor
            while cursor < len(cues) and len(acc) < len(n):
                acc += orig_cues_norm[cursor]
                cursor += 1
            if acc != n:
                if n.startswith(acc) or acc.startswith(n) or not n:
                    raise SrtError("SEGMENTATION_REQUIRES_WORDS", "splitting inside a cue requires .words.json")
                raise SrtError("WORDS_ALIGNMENT_FAILED", "segmentation text does not match whole original cues")
            start_ms = cues[start_cursor].start_ms
            end_ms = cues[cursor - 1].end_ms
            if end_ms <= start_ms:
                raise SrtError("SEGMENTATION_ALIGNMENT_FAILED", f"cue {i} has invalid duration")
            start_pos, end_pos = pos, pos + len(n)
            text = _insert_ascii_boundary_spaces(text, start_pos, end_pos, src_bounds, orig_norm)
            new_cues.append(Cue(i, str(i), f"{fmt_ms(start_ms)} --> {fmt_ms(end_ms)}", start_ms, end_ms,
                                text.split("\n") if "\n" in text else [text]))
            blocks.append({"cue": i, "text": text, "start_ms": start_ms, "end_ms": end_ms,
                           "source_cues": [cues[j].index for j in range(start_cursor, cursor)]})
            max_width = max(max_width, _display_width(text))
            max_duration = max(max_duration, end_ms - start_ms)
            max_span = max(max_span, cursor - start_cursor)
            if end_pos < len(orig_norm):
                out_bounds.append(end_pos)
            pos = end_pos
        if cursor != len(cues):
            raise SrtError("WORDS_ALIGNMENT_FAILED", "segmentation does not cover all original cues")
    retention = 1.0
    if src_bounds:
        retention = len(set(src_bounds) & set(out_bounds)) / len(src_bounds)
    # validate hard limits after alignment so details are concrete
    if max_width > MAX_CUE_WIDTH:
        raise _limit_error(f"max cue width {max_width} exceeds {MAX_CUE_WIDTH}")
    if max_duration > MAX_CUE_DURATION_MS:
        raise _limit_error(f"max cue duration {max_duration}ms exceeds {MAX_CUE_DURATION_MS}ms")
    if max_span > MAX_SOURCE_SPAN:
        raise _limit_error(f"cue spans {max_span} source cues; limit is {MAX_SOURCE_SPAN}")
    if len(cues) >= MIN_CUES_FOR_RETENTION and retention < MIN_BOUNDARY_RETENTION:
        raise _limit_error(f"boundary retention {retention:.2f} below {MIN_BOUNDARY_RETENTION:.2f}")
    meta = {"schema": "srte-segmentation/v1", "mode": "words" if tokens is not None else "cues",
            "cues": blocks, "source_cues": len(cues), "output_cues": len(new_cues),
            "boundary_retention": round(retention, 4), "max_display_width": max_width,
            "max_duration_ms": max_duration, "max_source_span": max_span,
            "source_word_count": len(tokens) if tokens is not None else 0}
    return new_cues, meta


def _source_span(start_pos: int, end_pos: int, src_ranges: list[tuple[int, int]]) -> int:
    count = 0
    for s, e in src_ranges:
        if start_pos < e and end_pos > s:
            count += 1
    return count
