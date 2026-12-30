"""SRT parsing, formatting and atomic file IO (stdlib only)."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

TIMING_RE = re.compile(
    r"^(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*"
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})(?:\s+.*)?$"
)


class SrtError(Exception):
    """Base error with a stable code."""

    def __init__(self, code: str, message: str, line: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.line = line

    def __str__(self) -> str:  # pragma: no cover - trivial
        loc = f" (line {self.line})" if self.line is not None else ""
        return f"{self.code}{loc}: {self.message}"


class SrtParseError(SrtError):
    pass


class OutputExistsError(SrtError):
    pass


@dataclass
class Cue:
    index: int
    number_raw: str
    timing_raw: str
    start_ms: int
    end_ms: int
    lines: list[str] = field(default_factory=list)
    line_no: int = 0

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def with_text(self, text: str) -> "Cue":
        return Cue(
            index=self.index,
            number_raw=self.number_raw,
            timing_raw=self.timing_raw,
            start_ms=self.start_ms,
            end_ms=self.end_ms,
            lines=text.split("\n"),
            line_no=self.line_no,
        )


@dataclass
class SrtDocument:
    cues: list[Cue]
    encoding: str = "utf-8"
    sha256: str = ""
    path: str = ""


def decode_bytes(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError as exc:
            raise SrtParseError("INVALID_ENCODING", f"invalid UTF-8 BOM input: {exc}") from exc
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16"), "utf-16"
        except UnicodeDecodeError as exc:
            raise SrtParseError("INVALID_ENCODING", f"invalid UTF-16 input: {exc}") from exc
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise SrtParseError("INVALID_ENCODING", "input is not valid UTF-8, UTF-16 or GB18030")


def _ms(h: str, m: str, s: str, ms: str) -> int:
    if int(m) >= 60 or int(s) >= 60:
        raise ValueError("minute/second out of range")
    return (int(h) * 3600 + int(m) * 60 + int(s)) * 1000 + int(ms)


def parse_srt_bytes(raw: bytes, path: str = "") -> SrtDocument:
    text, encoding = decode_bytes(raw)
    return parse_srt_text(text, encoding=encoding, sha256=hashlib.sha256(raw).hexdigest(), path=path)


def parse_srt_text(text: str, encoding: str = "utf-8", sha256: str = "", path: str = "") -> SrtDocument:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.split("\n")
    cues: list[Cue] = []
    i = 0
    n = len(lines)
    while i < n:
        while i < n and not lines[i].strip():
            i += 1
        if i >= n:
            break
        line_no = i + 1
        number_line = lines[i].strip()
        if not number_line.isdigit():
            raise SrtParseError(
                "EXPECTED_INDEX",
                f"expected numeric cue index, got {number_line[:40]!r}",
                line_no,
            )
        number = int(number_line)
        i += 1
        if i >= n or not lines[i].strip():
            raise SrtParseError("MISSING_TIMESTAMP", "missing timestamp line after cue index", i + 1)
        timing_line = lines[i].strip()
        timing_line_no = i + 1
        m = TIMING_RE.match(timing_line)
        if not m:
            raise SrtParseError("INVALID_TIMESTAMP", f"invalid timing line {timing_line[:80]!r}", timing_line_no)
        try:
            start_ms = _ms(m.group(1), m.group(2), m.group(3), m.group(4))
            end_ms = _ms(m.group(5), m.group(6), m.group(7), m.group(8))
        except ValueError as exc:
            raise SrtParseError("INVALID_TIMESTAMP", str(exc), timing_line_no) from exc
        if end_ms < start_ms:
            raise SrtParseError("TIMESTAMP_ORDER", "cue ends before it starts", timing_line_no)
        i += 1
        text_lines: list[str] = []
        while i < n and lines[i].strip():
            text_lines.append(lines[i].strip())
            i += 1
        if not text_lines:
            raise SrtParseError("MISSING_TEXT", "cue has no subtitle text", timing_line_no)
        cues.append(
            Cue(
                index=number,
                number_raw=number_line,
                timing_raw=timing_line,
                start_ms=start_ms,
                end_ms=end_ms,
                lines=text_lines,
                line_no=line_no,
            )
        )
    if not cues:
        raise SrtParseError("EMPTY_SRT", "no valid subtitle cues found", 1)
    return SrtDocument(cues=cues, encoding=encoding, sha256=sha256, path=path)


def read_srt(path: str | os.PathLike) -> SrtDocument:
    p = Path(path)
    try:
        raw = p.read_bytes()
    except OSError as exc:
        raise SrtError("INPUT_NOT_FOUND", f"cannot read input: {exc}") from exc
    return parse_srt_bytes(raw, path=str(p.resolve()))


def format_srt(cues: list[Cue]) -> str:
    blocks = []
    for cue in cues:
        blocks.append(f"{cue.number_raw}\n{cue.timing_raw}\n{cue.text}\n")
    return "\n".join(blocks)


def atomic_write_text(path: str | os.PathLike, content: str, *, overwrite: bool = True) -> None:
    target = Path(path)
    if target.exists() and not overwrite:
        raise OutputExistsError("OUTPUT_EXISTS", f"output already exists: {target}")
    if not target.parent.exists():
        raise SrtError("OUTPUT_DIR_MISSING", f"output directory does not exist: {target.parent}")
    tmp_name = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".srte-", suffix=".tmp", dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
        tmp_name = None
    except OSError as exc:
        raise SrtError("WRITE_FAILED", f"failed to write {target}: {exc}") from exc
    finally:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
