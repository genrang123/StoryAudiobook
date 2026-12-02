from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

__all__ = ["format_profile", "write_text"]

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INLINE_WS_RE = re.compile(r"[\r\n\t]+")
_MD_ESCAPE_RE = re.compile(r"([\\#*+\-\[\]()!`~_|:>=])")
_ORDERED_LIST_RE = re.compile(r"^(\s*\d+)\.", re.MULTILINE)
_PROVENANCE_LABELS = {
    "explicit": "Nguyên văn nêu (explicit)",
    "inferred": "AI suy ra (inferred)",
}


def _escape_markdown_line(text: str) -> str:
    escaped = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    escaped = _MD_ESCAPE_RE.sub(r"\\\1", escaped)
    return _ORDERED_LIST_RE.sub(r"\1\\.", escaped)


def _escape_inline(text: str) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", text)
    normalized = _INLINE_WS_RE.sub(" ", cleaned).strip()
    return _escape_markdown_line(normalized)


def _escape_blockquote(text: str, indent: str = "  > ") -> list[str]:
    cleaned = _CONTROL_CHARS_RE.sub("", text)
    normalized = cleaned.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
    stripped = normalized.strip("\n")
    if not stripped.strip():
        return []
    lines: list[str] = []
    for raw_line in stripped.split("\n"):
        line = _escape_markdown_line(raw_line.rstrip())
        lines.append(f"{indent}{line}" if line else indent.rstrip())
    return lines


def write_text(path: Path, content: object) -> None:
    if not isinstance(content, str):
        raise TypeError("Nội dung xuất phải là chuỗi văn bản.")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def format_profile(
    facts: list[tuple[str, str, str, str, str]],
    characters: list[tuple[str, str]],
) -> str:
    lines: list[str] = ["# Hồ sơ truyện", "", "## Nhân vật", ""]
    if not characters:
        lines.append("- *(Chưa có nhân vật)*")
    else:
        for name, detail in characters:
            safe_name = _escape_inline(name) or "(Không rõ tên)"
            safe_detail = _escape_inline(detail)
            if safe_detail:
                lines.append(f"- **{safe_name}**: {safe_detail}")
            else:
                lines.append(f"- **{safe_name}**")

    lines.extend(["", "## Nhận định theo chương", ""])
    if not facts:
        lines.append("- *(Chưa có nhận định)*")
        return "\n".join(lines) + "\n"

    by_chapter: dict[str, list[tuple[str, str, str, str]]] = {}
    for chapter, kind, claim, evidence, provenance in facts:
        prov_key = provenance.strip().lower()
        prov_label = _PROVENANCE_LABELS.get(prov_key)
        if prov_label is None:
            raise ValueError(
                f"Nguồn gốc nhận định không hợp lệ: {provenance!r} "
                "(chỉ chấp nhận 'explicit' hoặc 'inferred')."
            )
        chapter_title = _escape_inline(chapter) or "(Không rõ chương)"
        by_chapter.setdefault(chapter_title, []).append(
            (kind, claim, evidence, prov_label)
        )

    for chapter_title, entries in by_chapter.items():
        lines.append(f"### {chapter_title}")
        lines.append("")
        for kind, claim, evidence, prov_label in entries:
            safe_kind = _escape_inline(kind) or "Nhận định"
            safe_claim = _escape_inline(claim)
            lines.append(f"- **[{safe_kind}]** ({prov_label}) {safe_claim}".rstrip())
            lines.extend(_escape_blockquote(evidence))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
