"""Offline Japanese Kanji-to-kana reading preparation for eSpeak NG Japanese synthesis.

eSpeak NG's built-in ``ja`` voice accepts UTF-8 text but speaks raw Kanji ideographs
as ``"(en) Chinese letter"`` or hexadecimal codepoint names. This host-side helper
lazily converts only Japanese CJK/Kanji words into hiragana readings via ``pykakasi``
(preserving punctuation, whitespace, Latin words, numbers, and already-kana text)
so externally configured standalone ``tts_worker.py`` interpreters require no extra
third-party dependencies and stored/exported Japanese text remains unmodified.
"""

from __future__ import annotations

from collections.abc import Sequence
import importlib
import re
import threading
import unicodedata
from typing import Any, cast

__all__ = ["prepare_espeak_japanese_text"]

_KAKASI_LOCK = threading.Lock()
_kakasi_converter: Any = None

# Common Japanese variant kanji that Unicode NFC does not fold and pykakasi 2.3 drops/skips.
_KANJI_EQUIVALENTS_TRANS = str.maketrans(
    {
        "\U00020bb7": "吉",  # 𠮷 (e.g., 𠮷野家 -> 吉野家 -> よしのや)
        "\u9ad9": "高",  # 髙 (e.g., 髙橋 -> 高橋 -> たかはし)
        "\ufa11": "崎",  # 﨑 (e.g., 山﨑 -> 山崎 -> やまざき)
        "\U00020b9f": "叱",  # 𠮟 (Joyo 2010: 𠮟る -> 叱る -> しかる)
        "\u525d": "剥",  # 剝 (Joyo 2010: 剝がす -> 剥がす -> はがす)
        "\u5861": "填",  # 塡 (Joyo 2010: 充塡 -> 充填 -> じゅうてん)
        "\U0002123d": "土",  # 𡈽
        "\u5721": "土",  # 圡
        "\u6801": "柳",  # 栁
        "\u6852": "桑",  # 桒
        "\u7028": "瀬",  # 瀨
        "\u5fb7": "徳",  # 德
        "\U0002000b": "丈",  # 𠀋
    }
)

_IDEOGRAPHIC_FALLBACKS_TRANS = str.maketrans(
    {
        "\u3006": "しめ",  # 〆
        "\u3007": "まる",  # 〇
    }
)

_ESPEAK_SMALL_KANA_TRANS = str.maketrans(
    {
        "\u3095": "か",  # ゕ
        "\u3096": "け",  # ゖ
        "\u30f5": "か",  # ヵ
        "\u30f6": "け",  # ヶ
    }
)

_CJK_CLASS = (
    r"\u3004-\u3007\u303b"  # 〄, 々, 〆, 〇, 〻
    r"\u3400-\u4dbf"  # CJK Unified Ideographs Extension A
    r"\u4e00-\u9fff"  # CJK Unified Ideographs
    r"\uf900-\ufaff"  # CJK Compatibility Ideographs
    r"\U00020000-\U0002a6df"  # Extension B
    r"\U0002a700-\U0002ee5f"  # Extensions C-F, I
    r"\U0002f800-\U0002fa1f"  # CJK Compatibility Ideographs Supplement
    r"\U00030000-\U000323af"  # Extensions G-H
)
_KANA_CLASS = r"\u3041-\u3096\u3099-\u309f\u30a0-\u30fa\u30fc"
_VS_CLASS = r"\ufe00-\ufe0f\U000e0100-\U000e01ef"

_CJK_RE = re.compile(rf"[{_CJK_CLASS}]")
_VS_RE = re.compile(rf"[{_VS_CLASS}]")
_JP_SEGMENT_RE = re.compile(rf"[{_CJK_CLASS}{_KANA_CLASS}][{_CJK_CLASS}{_KANA_CLASS}{_VS_CLASS}]*")


def _get_kakasi_converter() -> Any:
    """Lazily initialize and cache a shared pykakasi converter instance."""
    global _kakasi_converter
    if _kakasi_converter is not None:
        return _kakasi_converter
    try:
        pykakasi_mod = importlib.import_module("pykakasi")
    except ImportError as exc:
        raise RuntimeError(
            "Thiếu thư viện 'pykakasi' để chuyển đổi chữ Hán tiếng Nhật sang kana ngoại tuyến cho eSpeak NG. "
            "Hãy cài đặt lại phụ thuộc ứng dụng (pykakasi>=2.3,<3)."
        ) from exc
    factory = getattr(pykakasi_mod, "kakasi", None)
    if not callable(factory):
        raise RuntimeError("Thư viện 'pykakasi' không hợp lệ (không tìm thấy hàm khởi tạo kakasi).")
    _kakasi_converter = factory()
    return _kakasi_converter


def _unconvertible_error(
    segment: str,
    chars: Sequence[str] = (),
    *,
    detail: str = "",
) -> ValueError:
    unique = list(dict.fromkeys(chars))
    if unique:
        formatted = ", ".join(f"{ch!r} (U+{ord(ch):04X})" for ch in unique)
        reason = f"Không thể chuyển chữ Hán {formatted} trong {segment!r} sang cách đọc kana cho eSpeak NG."
    else:
        suffix = f" ({detail})" if detail else ""
        reason = f"Không thể chuyển đoạn tiếng Nhật {segment!r} sang cách đọc kana đầy đủ cho eSpeak NG{suffix}."
    return ValueError(
        f"{reason} Hãy cung cấp cách đọc kana (hiragana/katakana) hoặc chọn giọng đọc cục bộ khác "
        "(ví dụ OmniVoice hoặc Kokoro)."
    )


def _parse_kakasi_items(raw_items: Any, segment: str) -> list[tuple[str, str]]:
    if not isinstance(raw_items, list):
        raise RuntimeError("Bộ chuyển đổi pykakasi trả về dữ liệu không hợp lệ.")
    parsed: list[tuple[str, str]] = []
    for raw_item in cast(list[object], raw_items):
        if not isinstance(raw_item, dict):
            raise _unconvertible_error(segment, detail="dữ liệu ánh xạ không hợp lệ")
        item = cast(dict[object, object], raw_item)
        orig = item.get("orig")
        hira = item.get("hira")
        if not isinstance(orig, str) or not isinstance(hira, str) or not orig:
            raise _unconvertible_error(segment, detail="dữ liệu ánh xạ thiếu orig hoặc hira")
        parsed.append((orig, hira))
    return parsed


def _convert_cjk_segment(converter: Any, segment: str) -> str:
    """Convert one CJK-containing Japanese segment in one pass with strict coverage verification."""
    normalized = unicodedata.normalize("NFC", _VS_RE.sub("", segment)).translate(_KANJI_EQUIVALENTS_TRANS)
    if not _CJK_RE.search(normalized):
        return normalized.translate(_ESPEAK_SMALL_KANA_TRANS)

    items = _parse_kakasi_items(converter.convert(normalized), segment)
    covered = "".join(orig for orig, _ in items)
    if covered != normalized:
        bad_chars = [ch for orig, hira in items if not hira for ch in _CJK_RE.findall(orig)]
        bad_chars.extend(ch for ch in _CJK_RE.findall(normalized) if ch not in covered)
        raise _unconvertible_error(segment, bad_chars, detail="ký tự bị bỏ sót hoặc sai lệch")

    parts: list[str] = []
    for orig, hira in items:
        if not _CJK_RE.search(orig):
            parts.append(orig.translate(_ESPEAK_SMALL_KANA_TRANS))
            continue
        if not hira:
            raise _unconvertible_error(segment, _CJK_RE.findall(orig))
        rendered = _VS_RE.sub("", hira).translate(_IDEOGRAPHIC_FALLBACKS_TRANS)
        leftover = _CJK_RE.findall(rendered)
        if leftover or not rendered.strip():
            raise _unconvertible_error(segment, leftover or _CJK_RE.findall(orig))
        parts.append(rendered.translate(_ESPEAK_SMALL_KANA_TRANS))
    return "".join(parts)


def prepare_espeak_japanese_text(text: str) -> str:
    """Convert Japanese Kanji/CJK words in *text* into kana readings for eSpeak NG ``ja``.

    - Preserves non-Japanese text (punctuation, spaces, Latin words, numbers) and
      kana-only Japanese segments verbatim.
    - Normalizes canonical compatibility ideographs and common Japanese kanji variants
      (for example ``𠮷 -> 吉``) so dictionary readings stay accurate.
    - Verifies full one-pass source coverage and fails closed with an actionable
      ``ValueError`` instead of silently omitting or truncating unconvertible ideographs.
    - Never silently substitutes English speech when ``pykakasi`` is unavailable.
    """
    if not text:
        return text
    if not _CJK_RE.search(text):
        return text.translate(_ESPEAK_SMALL_KANA_TRANS)

    with _KAKASI_LOCK:
        converter = _get_kakasi_converter()

        def _replace(match: re.Match[str]) -> str:
            segment = match.group(0)
            if not _CJK_RE.search(segment):
                return _VS_RE.sub("", segment).translate(_ESPEAK_SMALL_KANA_TRANS)
            return _convert_cjk_segment(converter, segment)

        return _JP_SEGMENT_RE.sub(_replace, text)
