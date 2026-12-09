"""Single source of truth for StoryAudiobook 5-phase Studio pipeline evaluation and blockers."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
import hashlib
import json
from typing import Any

from ..chat.chat_client import ChatConfig
from ..json_types import is_dict
from ..pipeline.readiness import ReadinessReport
from ..pipeline.script_pipeline import is_dialogue_narrator_span
from ..pipeline.voice_selection import has_uncertain_voice, voice_work_state
from ..pipeline.workflow import (
    PHASE_IDS,
    PHASE_LABELS,
    chapter_has_complete_translation,
    included_chapters,
    needs_scene,
    voice_roles,
)
from ..projects.editions import (
    DEFAULT_PURPOSE,
    edition_purpose as read_edition_purpose,
    is_original_language,
    is_supported_edition,
    volume_source_info,
)
from ..projects.store import (
    Chapter,
    Project,
    active_chapters_source,
    is_legacy_schema,
    table_columns,
    table_exists,
)
from .i18n import current_locale, localize_readiness_detail, phase_label, t

__all__ = [
    "PHASE_IDS",
    "PHASE_LABELS",
    "PipelinePlan",
    "collect_uncertain_items",
    "compute_scope_revision",
    "evaluate_pipeline_plan",
    "find_dialogue_narrator_issues",
    "missing_setup_info",
]

_ANALYZE_WORK_KINDS: frozenset[str] = frozenset(
    {"prescan", "script", "reconcile", "speaker_repair", "analyze", "scene"}
)
_TRANSLATE_WORK_KINDS: frozenset[str] = frozenset(
    {"script_translation", "translate", "address"}
)
_VOICE_WORK_KINDS: frozenset[str] = frozenset({"voice"})

_SETUP_TAB_LABELS: dict[str, str] = {
    "ai": "Mở Cài đặt AI",
    "tts": "Mở Cài đặt giọng đọc TTS",
    "ffmpeg": "Mở Cài đặt FFmpeg",
}

_SETUP_PHRASES: dict[str, str] = {
    "ai": "kết nối AI",
    "tts": "bộ giọng đọc offline (TTS)",
    "ffmpeg": "FFmpeg (MP3)",
}

_SETUP_CODES: dict[str, str] = {
    "ai": "missing_ai_config",
    "tts": "missing_tts_config",
    "ffmpeg": "missing_ffmpeg",
}


@dataclass(frozen=True)
class PipelinePlan:
    """Unified read/write evaluation of the 5 Studio phases, blockers, and scope revision."""

    supports_pipeline: bool
    scoped_all: list[Chapter]
    scoped_included: list[Chapter]
    dialogue_issues: list[dict[str, Any]]
    dialogue_issues_by_chapter: dict[int, dict[str, Any]]
    uncertain_items: list[dict[str, Any]]
    uncertain_by_phase: dict[str, list[dict[str, Any]]]
    phases: list[dict[str, Any]]
    phase_map: dict[str, dict[str, Any]]
    next_phase: str | None
    finished: bool
    needs_chat_any: bool
    scope_revision: str
    chapter_analyzed: dict[int, bool]
    chapter_translated: dict[int, bool]
    chapter_audio_ready: dict[int, bool]
    edition_mode: str = "translation"
    edition_purpose: str = DEFAULT_PURPOSE
    chapter_is_original: dict[int, bool] = field(default_factory=lambda: {})
    unconfirmed_volume_ids: tuple[int, ...] = ()

    def phase_control(self, phase_id: str) -> dict[str, Any]:
        return self.phase_map[phase_id]


def find_dialogue_narrator_issues(
    project: Project,
    scoped_all: list[Chapter],
    scoped_included: list[Chapter],
) -> list[dict[str, Any]]:
    """Pure read-only scan for dialogue spans assigned to SYS_NARRATOR."""
    index_by_id = {ch.id: idx for idx, ch in enumerate(scoped_all, 1)}
    issues: list[dict[str, Any]] = []
    for ch in scoped_included:
        flagged = [
            span.id
            for span in project.spans(ch.id)
            if is_dialogue_narrator_span(project, span)
        ]
        if flagged:
            issues.append(
                {
                    "chapter_id": ch.id,
                    "chapter_index": index_by_id.get(ch.id, 1),
                    "chapter_title": ch.title,
                    "flagged_spans": flagged,
                    "first_span_id": flagged[0],
                    "count": len(flagged),
                }
            )
    return issues


def _owning_phase_for_kind(kind: str) -> str | None:
    if kind in _ANALYZE_WORK_KINDS:
        return "analyze"
    if kind in _TRANSLATE_WORK_KINDS:
        return "translate"
    if kind in _VOICE_WORK_KINDS:
        return "assign_voices"
    return None


def collect_uncertain_items(
    project: Project,
    scoped_included: list[Chapter],
    *,
    volume_id: int | None,
    target_lang: str,
    phase: str | None = None,
) -> list[dict[str, Any]]:
    """Pure read-only collection of all uncertain units, including prescans and legacy book-wide voices."""
    if not scoped_included:
        return []
    chapter_volumes = {ch.id: ch.volume_id for ch in scoped_included}
    chapter_ids = list(chapter_volumes)
    volume_ids = sorted(set(chapter_volumes.values()))

    items: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int | None, int | None, str, str, int]] = set()

    # 1) Direct chapter work rows
    placeholders = ",".join("?" * len(chapter_ids))
    rows = project.db.execute(
        f"""SELECT chapter, kind, version, unit, fingerprint
            FROM work
            WHERE state='uncertain' AND chapter IN ({placeholders})
            ORDER BY chapter, kind, version, unit""",
        tuple(chapter_ids),
    ).fetchall()
    for ch_id_raw, kind_raw, ver_raw, unit_raw, fp_raw in rows:
        kind = str(kind_raw)
        owner = _owning_phase_for_kind(kind)
        if owner is None or (phase is not None and owner != phase):
            continue
        ch_id = int(ch_id_raw)
        ver = str(ver_raw)
        unit = int(unit_raw)
        if owner == "translate" and ver and ver != target_lang:
            continue
        if owner == "assign_voices" and ver and ver != target_lang:
            continue
        vol_id = chapter_volumes.get(ch_id)
        dedup = (owner, ch_id, vol_id, kind, ver, unit)
        if dedup in seen_keys:
            continue
        seen_keys.add(dedup)
        items.append(
            {
                "phase": owner,
                "chapter_id": ch_id,
                "volume_id": vol_id,
                "kind": kind,
                "version": ver,
                "unit": unit,
                "fingerprint": str(fp_raw or ""),
            }
        )

    # 1b) Durable script_chunks uncertain rows without a matching work row
    if table_exists(project.db, "script_chunks"):
        chunk_rows = project.db.execute(
            f"""SELECT chapter, version, unit, fingerprint
                FROM script_chunks
                WHERE state='uncertain' AND chapter IN ({placeholders})
                ORDER BY chapter, version, unit""",
            tuple(chapter_ids),
        ).fetchall()
        for ch_id_raw, ver_raw, unit_raw, fp_raw in chunk_rows:
            ch_id = int(ch_id_raw)
            ver = str(ver_raw)
            raw_unit = int(unit_raw)
            vol_id = chapter_volumes.get(ch_id)
            if raw_unit == -1:
                owner, kind, unit = "analyze", "reconcile", 0
            elif raw_unit <= -2:
                owner, kind, unit = "analyze", "script", -2 - raw_unit
            else:
                if ("analyze", ch_id, vol_id, "script", ver, raw_unit) in seen_keys:
                    continue
                if project.db.execute(
                    "SELECT 1 FROM work WHERE chapter=? AND kind='script' AND version=? AND unit=? AND state='uncertain' LIMIT 1",
                    (ch_id, ver, raw_unit),
                ).fetchone():
                    continue
                owner, kind, unit = "translate", "script_translation", raw_unit
            if phase is not None and owner != phase:
                continue
            if owner == "translate" and ver and ver != target_lang:
                continue
            chunk_dedup: tuple[str, int | None, int | None, str, str, int] = (
                owner,
                ch_id,
                vol_id,
                kind,
                ver,
                unit,
            )
            if chunk_dedup in seen_keys:
                continue
            seen_keys.add(chunk_dedup)
            items.append(
                {
                    "phase": owner,
                    "chapter_id": ch_id,
                    "volume_id": vol_id,
                    "kind": kind,
                    "version": ver,
                    "unit": unit,
                    "fingerprint": str(fp_raw or ""),
                }
            )

    # 2) Volume-wide prescan uncertain rows (may live on a different chapter of the same volume)
    if phase is None or phase == "analyze":
        src = active_chapters_source(project.db)
        has_volume_col = not (
            src == "chapters"
            and is_legacy_schema(project.db, 6)
            and "volume_id" not in table_columns(project.db, "chapters")
        )
        if has_volume_col and volume_ids:
            vol_placeholders = ",".join("?" * len(volume_ids))
            prescan_rows = project.db.execute(
                f"""SELECT w.chapter, c.volume_id, w.kind, w.version, w.unit, w.fingerprint
                    FROM work w JOIN {src} c ON c.id=w.chapter
                    WHERE w.kind='prescan' AND w.state='uncertain' AND c.volume_id IN ({vol_placeholders})
                    ORDER BY c.volume_id, w.chapter, w.unit""",
                tuple(volume_ids),
            ).fetchall()
            for ch_id_raw, vol_raw, kind_raw, ver_raw, unit_raw, fp_raw in prescan_rows:
                ch_id = int(ch_id_raw)
                vol = int(vol_raw)
                dedup = ("analyze", ch_id, vol, str(kind_raw), str(ver_raw), int(unit_raw))
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                items.append(
                    {
                        "phase": "analyze",
                        "chapter_id": ch_id,
                        "volume_id": vol,
                        "kind": str(kind_raw),
                        "version": str(ver_raw),
                        "unit": int(unit_raw),
                        "fingerprint": str(fp_raw or ""),
                    }
                )
        if table_exists(project.db, "volume_prescans") and table_exists(project.db, "volume_runs") and volume_ids:
            vol_placeholders = ",".join("?" * len(volume_ids))
            vp_rows = project.db.execute(
                f"""SELECT p.volume_id, p.fingerprint
                    FROM volume_prescans p
                    JOIN volume_runs r ON r.volume_id=p.volume_id AND r.number=p.run_number AND r.active=1
                    WHERE p.state='uncertain' AND p.volume_id IN ({vol_placeholders})
                    ORDER BY p.volume_id""",
                tuple(volume_ids),
            ).fetchall()
            covered_vols = {
                int(item["volume_id"])
                for item in items
                if item["kind"] == "prescan" and item["volume_id"] is not None
            }
            for vol_raw, fp_raw in vp_rows:
                vol = int(vol_raw)
                if vol in covered_vols:
                    continue
                anchor_ch_id: int | None = None
                if has_volume_col:
                    anchor_row = project.db.execute(
                        f"""SELECT id FROM {src}
                            WHERE volume_id=? AND included=1 AND trim(text, char(9,10,13,32))<>''
                            ORDER BY id LIMIT 1""",
                        (vol,),
                    ).fetchone()
                    if anchor_row is None:
                        anchor_row = project.db.execute(
                            f"SELECT id FROM {src} WHERE volume_id=? ORDER BY id LIMIT 1",
                            (vol,),
                        ).fetchone()
                    if anchor_row is not None:
                        anchor_ch_id = int(anchor_row[0])
                if anchor_ch_id is None:
                    anchor_ch_id = next(
                        (ch.id for ch in scoped_included if ch.volume_id == vol),
                        None,
                    )
                prescan_dedup: tuple[str, int | None, int | None, str, str, int] = (
                    "analyze",
                    anchor_ch_id,
                    vol,
                    "prescan",
                    "",
                    0,
                )
                if prescan_dedup in seen_keys:
                    continue
                seen_keys.add(prescan_dedup)
                items.append(
                    {
                        "phase": "analyze",
                        "chapter_id": anchor_ch_id,
                        "volume_id": vol,
                        "kind": "prescan",
                        "version": "",
                        "unit": 0,
                        "fingerprint": str(fp_raw or ""),
                    }
                )

    # 3) Per-volume & legacy book-wide uncertain voice receipts
    if phase is None or phase == "assign_voices":
        src = active_chapters_source(project.db)
        has_volume_col = not (
            src == "chapters"
            and is_legacy_schema(project.db, 6)
            and "volume_id" not in table_columns(project.db, "chapters")
        )
        if has_volume_col and volume_ids:
            vol_placeholders = ",".join("?" * len(volume_ids))
            voice_rows = project.db.execute(
                f"""SELECT w.chapter, c.volume_id, w.version, w.unit, w.fingerprint
                    FROM work w JOIN {src} c ON c.id=w.chapter
                    WHERE w.kind='voice' AND w.version=? AND w.state='uncertain'
                      AND c.volume_id IN ({vol_placeholders})
                    ORDER BY c.volume_id, w.chapter, w.unit""",
                (target_lang, *volume_ids),
            ).fetchall()
            for ch_id_raw, vol_raw, ver_raw, unit_raw, fp_raw in voice_rows:
                ch_id = int(ch_id_raw)
                vol = int(vol_raw)
                dedup = ("assign_voices", ch_id, vol, "voice", str(ver_raw), int(unit_raw))
                if dedup in seen_keys:
                    continue
                seen_keys.add(dedup)
                items.append(
                    {
                        "phase": "assign_voices",
                        "chapter_id": ch_id,
                        "volume_id": vol,
                        "kind": "voice",
                        "version": str(ver_raw),
                        "unit": int(unit_raw),
                        "fingerprint": str(fp_raw or ""),
                    }
                )
        has_any_voice_item = any(item["phase"] == "assign_voices" for item in items)
        if not has_any_voice_item and (
            has_uncertain_voice(project, target_lang, volume_id)
            or voice_work_state(project, target_lang) == "uncertain"
        ):
            raw_voice = project.setting(f"voice_work:{target_lang}")
            fp = ""
            if raw_voice:
                try:
                    parsed: object = json.loads(raw_voice)
                    if is_dict(parsed):
                        raw_fp: object = parsed.get("fingerprint")
                        if isinstance(raw_fp, str):
                            fp = raw_fp
                except ValueError:
                    pass
            items.append(
                {
                    "phase": "assign_voices",
                    "chapter_id": None,
                    "volume_id": volume_id,
                    "kind": "voice",
                    "version": target_lang,
                    "unit": 0,
                    "fingerprint": fp,
                    "legacy_book_wide": True,
                }
            )

    return items


def missing_setup_info(
    readiness_report: ReadinessReport,
    which_fn: Callable[[str], str | None],
    *,
    need_ai: bool,
    need_tts: bool,
    need_ffmpeg: bool,
) -> dict[str, Any] | None:
    """Return specific missing-setup blocker with settings_tab hint, or None when ready."""
    missing: list[str] = []
    if need_ai and readiness_report.ai.state == "missing":
        missing.append("ai")
    if need_tts and readiness_report.tts.state == "missing":
        missing.append("tts")
    if need_ffmpeg and (
        readiness_report.ffmpeg.state == "missing" or which_fn("ffmpeg") is None
    ):
        missing.append("ffmpeg")
    if not missing:
        return None

    primary = missing[0]
    if len(missing) == 1:
        if primary == "ai":
            message = t(
                "Chưa thiết lập kết nối AI (địa chỉ máy chủ và tên mô hình). "
                "Mở Cài đặt → Kết nối AI để cấu hình trước khi chạy."
            )
        elif primary == "tts":
            message = t(
                "Chưa sẵn sàng bộ giọng đọc offline (TTS): {detail} "
                "Mở Cài đặt → Giọng đọc TTS để thiết lập.",
                detail=localize_readiness_detail(readiness_report.tts.detail),
            )
        else:
            message = t(
                "Chưa sẵn sàng FFmpeg để xuất MP3: {detail} "
                "Mở Cài đặt → FFmpeg để kiểm tra.",
                detail=localize_readiness_detail(readiness_report.ffmpeg.detail),
            )
    else:
        missing_names = ", ".join(t(_SETUP_PHRASES[k]) for k in missing)
        message = t("Cần hoàn tất cấu hình còn thiếu trong Cài đặt: {missing_names}.", missing_names=missing_names)

    return {
        "code": _SETUP_CODES[primary],
        "settings_tab": primary,
        "missing_setup": missing,
        "label": t(_SETUP_TAB_LABELS[primary]),
        "message": message,
    }


def _chapter_is_analyzed_clean(
    project: Project,
    chapter: Chapter,
    *,
    flagged_chapters: set[int],
    uncertain_analyze_chapters: set[int],
    uncertain_analyze_volumes: set[int],
) -> bool:
    if chapter.id in flagged_chapters or chapter.id in uncertain_analyze_chapters:
        return False
    if chapter.volume_id in uncertain_analyze_volumes:
        return False
    if needs_scene(project, chapter.id):
        return False
    analyze_st = project.status(chapter.id, "analyze", "")
    if analyze_st in {"uncertain", "failed"}:
        return False
    spans = project.spans(chapter.id)
    if not spans:
        return False
    cursor = 0
    for span in spans:
        if span.start != cursor or span.end <= span.start or span.end > len(chapter.text):
            return False
        cursor = span.end
    if cursor != len(chapter.text):
        return False
    if analyze_st == "done":
        return True
    # Legacy DBs (e.g. v7/v11) may have complete valid spans without a chapter_runs analyze marker.
    has_script_chunks = table_exists(project.db, "script_chunks")
    if has_script_chunks:
        pending_chunk = project.db.execute(
            "SELECT 1 FROM script_chunks WHERE chapter=? AND unit<0 AND state<>'done' LIMIT 1",
            (chapter.id,),
        ).fetchone()
        if pending_chunk:
            return False
    pending_work = project.db.execute(
        "SELECT 1 FROM work WHERE chapter=? AND kind IN ('script','reconcile') AND state<>'done' LIMIT 1",
        (chapter.id,),
    ).fetchone()
    if pending_work:
        return False
    explicit_pending = project.db.execute(
        "SELECT 1 FROM chapter_runs WHERE chapter=? AND kind='analyze' AND version='' AND state='pending' LIMIT 1",
        (chapter.id,),
    ).fetchone()
    return explicit_pending is None


def compute_scope_revision(
    *,
    active_run_number: int,
    selected_volume: int | None,
    target_lang: str,
    engine: str,
    tts_identity: str,
    chapter_states: list[tuple[int, bool, bool, bool, bool]],
    voice_assignments: dict[str, tuple[str, str, bool]],
    merged_available: bool,
    uncertain_items: list[dict[str, Any]],
    edition_purpose: str = DEFAULT_PURPOSE,
    volume_sources: Sequence[tuple[int, str, bool, bool]] = (),
    commercial_status: str = "",
) -> str:
    payload = {
        "run": active_run_number,
        "volume": selected_volume,
        "lang": target_lang,
        "purpose": edition_purpose,
        "sources": list(volume_sources),
        "commercial_status": commercial_status,
        "engine": engine,
        "tts": tts_identity,
        "chapters": chapter_states,
        "voices": sorted(
            (role, model, voice, locked)
            for role, (model, voice, locked) in voice_assignments.items()
        ),
        "merged": merged_available,
        "uncertain": [
            (
                item.get("phase"),
                item.get("chapter_id"),
                item.get("volume_id"),
                item.get("kind"),
                item.get("version"),
                item.get("unit"),
                item.get("fingerprint"),
            )
            for item in uncertain_items
        ],
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:24]


def _dialogue_blocker(issues: list[dict[str, Any]]) -> dict[str, Any]:
    first = issues[0]
    total_flagged = sum(int(item["count"]) for item in issues)
    return {
        "code": "dialogue_narrator_speaker",
        "message": t(
            "Có {count} đoạn thoại đang gắn vai người kể hệ thống (SYS_NARRATOR) tại {chapter_title}. "
            "Cần sửa người nói trước khi tiếp tục.",
            count=total_flagged,
            chapter_title=first["chapter_title"],
        ),
        "chapter_id": first["chapter_id"],
        "chapter_index": first["chapter_index"],
        "chapter_title": first["chapter_title"],
        "span_id": first["first_span_id"],
        "flagged_spans": list(first["flagged_spans"]),
        "issue_count": total_flagged,
        "chapters": [
            {
                "chapter_id": item["chapter_id"],
                "chapter_title": item["chapter_title"],
                "span_id": item["first_span_id"],
                "count": item["count"],
            }
            for item in issues
        ],
    }


def _source_confirmation_blocker(unconfirmed_volume_ids: Sequence[int]) -> dict[str, Any]:
    return {
        "code": "source_language_required",
        "volume_ids": list(unconfirmed_volume_ids),
        "message": t(
            "Chưa xác nhận ngôn ngữ gốc cho tập mới tải lên. "
            "Hãy chọn và xác nhận ngôn ngữ gốc của truyện trước khi chạy xử lý có tính phí."
        ),
    }


def _commercial_blocker(policy: Mapping[str, Any]) -> dict[str, Any]:
    code = str(policy.get("code") or "commercial_rights_unverified")
    message = str(
        policy.get("message")
        or t(
            "Bản Để bán yêu cầu bộ đọc và tất cả giọng trong MP3 đã được xác minh quyền thương mại. "
            "Bạn vẫn có thể Phân tích và Dịch trước."
        )
    )
    return {
        "code": code,
        "purpose": "commercial",
        "message": message,
    }


def evaluate_pipeline_plan(
    project: Project,
    all_chapters: list[Chapter],
    *,
    selected_volume: int | None,
    target_lang: str,
    readiness_report: ReadinessReport,
    which_fn: Callable[[str], str | None],
    job_active: bool,
    active_phase: str | None,
    active_run_number: int,
    chat_cfg: ChatConfig | None = None,
    tts_identity: str = "",
    catalog_loaded: bool = False,
    catalog_base_voice_ids: set[str] | None = None,
    merged_audio_available: bool = False,
    voice_strategy: str = "ai",
    active_phase_skip_if_complete: bool = False,
    busy_message: str | None = None,
    expected_audio_fingerprints: Mapping[int, str | None] | None = None,
    edition_purpose: str | None = None,
    commercial_policy: Mapping[str, Any] | None = None,
) -> PipelinePlan:
    """Compute the 5-phase Studio plan, artifact counts, blockers, and scope revision."""
    effective_busy_message = t("Dự án đang chạy nền.") if busy_message is None else busy_message
    supports_pipeline = is_supported_edition(target_lang)
    effective_purpose = (
        edition_purpose
        if edition_purpose in {"personal", "commercial"}
        else read_edition_purpose(project, target_lang)
    )
    engine = readiness_report.tts_engine
    scoped_all = [
        c for c in all_chapters if selected_volume is None or c.volume_id == selected_volume
    ]
    scoped_included = included_chapters(all_chapters, selected_volume)

    scoped_vol_ids = sorted({c.volume_id for c in scoped_included})
    vol_source_infos = {vid: volume_source_info(project, vid) for vid in scoped_vol_ids}
    unconfirmed_volume_ids = tuple(
        vid for vid in scoped_vol_ids if vol_source_infos[vid].needs_confirmation
    )
    volume_source_states = tuple(
        (
            vid,
            vol_source_infos[vid].language,
            vol_source_infos[vid].confirmed,
            vol_source_infos[vid].needs_confirmation,
        )
        for vid in scoped_vol_ids
    )
    chapter_is_original: dict[int, bool] = {
        ch.id: is_original_language(vol_source_infos[ch.volume_id].language, target_lang)
        for ch in scoped_included
    }
    all_original = bool(scoped_included) and all(chapter_is_original.values())
    foreign_chapters = [ch for ch in scoped_included if not chapter_is_original[ch.id]]
    edition_mode = "original" if all_original else "translation"

    dialogue_issues = find_dialogue_narrator_issues(project, scoped_all, scoped_included)
    dialogue_by_chapter = {int(item["chapter_id"]): item for item in dialogue_issues}
    flagged_chapters = set(dialogue_by_chapter)

    uncertain_items = (
        collect_uncertain_items(
            project,
            scoped_included,
            volume_id=selected_volume,
            target_lang=target_lang,
        )
        if supports_pipeline
        else []
    )
    uncertain_by_phase: dict[str, list[dict[str, Any]]] = {pid: [] for pid in PHASE_IDS}
    for item in uncertain_items:
        owner = str(item["phase"])
        if owner == "translate":
            cid_u = item.get("chapter_id")
            if isinstance(cid_u, int) and chapter_is_original.get(cid_u, False):
                continue
        if owner in uncertain_by_phase:
            uncertain_by_phase[owner].append(item)

    uncertain_analyze_chapters = {
        int(item["chapter_id"])
        for item in uncertain_by_phase["analyze"]
        if item["chapter_id"] is not None
    }
    uncertain_analyze_volumes = {
        int(item["volume_id"])
        for item in uncertain_by_phase["analyze"]
        if item["kind"] == "prescan" and item["volume_id"] is not None
    }
    uncertain_translate_chapters = {
        int(item["chapter_id"])
        for item in uncertain_by_phase["translate"]
        if item["chapter_id"] is not None
    }

    # Per-chapter artifact evaluation (pure read-only)
    chapter_analyzed: dict[int, bool] = {}
    chapter_translated: dict[int, bool] = {}
    chapter_audio_own: dict[int, bool] = {}
    chapter_audio_any: dict[int, bool] = {}
    chapter_rev_rows: list[tuple[int, bool, bool, bool, bool]] = []
    export_covered: set[int] | None = None

    for ch in scoped_included:
        is_analyzed = _chapter_is_analyzed_clean(
            project,
            ch,
            flagged_chapters=flagged_chapters,
            uncertain_analyze_chapters=uncertain_analyze_chapters,
            uncertain_analyze_volumes=uncertain_analyze_volumes,
        )
        if chapter_is_original[ch.id]:
            is_translated = True
        else:
            trans_st = project.status(ch.id, "translate", target_lang)
            is_translated = (
                ch.id not in uncertain_translate_chapters
                and trans_st not in {"uncertain", "failed"}
                and chapter_has_complete_translation(project, ch, target_lang)
            )
        own_audio = (
            project.audio_current_path(
                ch.id,
                target_lang,
                allow_export=False,
                expected_fingerprints=expected_audio_fingerprints,
            )
            is not None
        )
        if own_audio:
            any_audio = True
        else:
            if export_covered is None:
                candidate_scopes = [str(v) for v in sorted({c.volume_id for c in scoped_included})]
                candidate_scopes.append("all")
                export_covered = project.valid_export_chapters(
                    target_lang,
                    candidate_scopes,
                    expected_fingerprints=expected_audio_fingerprints,
                )
            any_audio = ch.id in export_covered
        chapter_analyzed[ch.id] = is_analyzed
        chapter_translated[ch.id] = is_translated
        chapter_audio_own[ch.id] = own_audio
        chapter_audio_any[ch.id] = any_audio
        chapter_rev_rows.append((ch.id, is_analyzed, is_translated, own_audio, any_audio))

    total_chapters = len(scoped_included)
    analyzed_done = sum(1 for v in chapter_analyzed.values() if v)
    foreign_total = len(foreign_chapters)
    translated_done = sum(1 for ch in foreign_chapters if chapter_translated[ch.id])

    # Legacy merged-only projects: if a valid merged export covers all chapters and all chapters have current audio
    all_audio_via_export = bool(
        total_chapters > 0
        and merged_audio_available
        and all(chapter_audio_any.values())
    )
    audio_done = (
        sum(1 for v in chapter_audio_any.values() if v)
        if all_audio_via_export
        else sum(1 for v in chapter_audio_own.values() if v)
    )

    # Phase 3 (assign_voices) evaluation
    required_roles = voice_roles(project, selected_volume) if scoped_included else {}
    assignments = project.voice_assignments(target_lang, engine)
    valid_base_ids = catalog_base_voice_ids or set()
    assigned_valid_count = 0
    for role in required_roles:
        entry = assignments.get(role)
        if entry is None:
            continue
        model_id, voice_id, _ = entry
        if not voice_id:
            continue
        if tts_identity and model_id != tts_identity:
            continue
        if catalog_loaded and voice_id not in valid_base_ids:
            continue
        assigned_valid_count += 1

    roles_total = len(required_roles)
    # Phase 3 is done only when Phase 1 has produced roles (and is clean) AND every required role is validly assigned
    analyze_complete = bool(
        total_chapters > 0
        and analyzed_done == total_chapters
        and not dialogue_issues
        and not uncertain_by_phase["analyze"]
    )
    if all_original:
        translate_complete = bool(total_chapters > 0)
    else:
        translate_complete = bool(
            analyze_complete
            and foreign_total > 0
            and translated_done == foreign_total
            and not uncertain_by_phase["translate"]
        )
    voices_complete = bool(
        analyze_complete
        and roles_total > 0
        and assigned_valid_count == roles_total
        and not uncertain_by_phase["assign_voices"]
        and (bool(tts_identity) or readiness_report.tts.state != "missing")
    )
    synthesize_complete = bool(
        analyze_complete
        and translate_complete
        and total_chapters > 0
        and audio_done == total_chapters
    )
    merge_complete = bool(
        synthesize_complete
        and merged_audio_available
        and all(chapter_audio_any.values())
    )

    commercial_status = (
        str(commercial_policy.get("status") or "")
        if commercial_policy is not None and effective_purpose == "commercial"
        else ""
    )
    commercial_engine_blocked = bool(
        commercial_policy is not None
        and effective_purpose == "commercial"
        and commercial_policy.get("engine_eligible") is False
    )
    commercial_audio_blocked = bool(
        commercial_policy is not None
        and effective_purpose == "commercial"
        and commercial_policy.get("audio_allowed") is False
    )
    commercial_export_blocked = bool(
        commercial_policy is not None
        and effective_purpose == "commercial"
        and commercial_policy.get("export_allowed") is False
    )

    scope_revision = compute_scope_revision(
        active_run_number=active_run_number,
        selected_volume=selected_volume,
        target_lang=target_lang,
        engine=engine,
        tts_identity=tts_identity,
        chapter_states=chapter_rev_rows,
        voice_assignments=assignments,
        merged_available=merged_audio_available,
        uncertain_items=uncertain_items,
        edition_purpose=effective_purpose,
        volume_sources=volume_source_states,
        commercial_status=commercial_status,
    )

    # Build 5 ordered phase descriptors
    phases: list[dict[str, Any]] = []
    phase_map: dict[str, dict[str, Any]] = {}

    def _finalize_phase(
        phase_id: str,
        index: int,
        done_units: int,
        total_units: int,
        is_complete: bool,
        may_incur_ai_cost: bool,
        blockers: list[dict[str, Any]],
        *,
        skipped: bool = False,
    ) -> None:
        uncertain_list = uncertain_by_phase[phase_id]
        if job_active:
            is_running_here = active_phase == phase_id and not (
                active_phase_skip_if_complete and is_complete
            )
            if is_running_here:
                state = "running"
            elif is_complete:
                state = "done"
            else:
                state = "blocked"
            can_run = False
            if not is_running_here and not is_complete:
                blockers = [{"code": "project_busy", "message": effective_busy_message}, *blockers]
        elif not scoped_included:
            state = "blocked"
            can_run = False
            blockers = [
                {"code": "no_chapters", "message": t("Chưa có chương nào được bật trong phạm vi.")}
            ]
        elif not supports_pipeline:
            state = "blocked"
            can_run = False
            unsupported_msg = (
                f"Web Studio currently supports Vietnamese (vi), English (en), and Chinese (zh) as target languages; '{target_lang}' is not supported yet."
                if current_locale() == "en"
                else t(
                    "Studio web hiện chỉ hỗ trợ ngôn ngữ đích tiếng Việt (vi), tiếng Anh (en) và tiếng Trung (zh), chưa hỗ trợ '{target_lang}'.",
                    target_lang=target_lang,
                )
            )
            blockers = [
                {
                    "code": "unsupported_language",
                    "message": unsupported_msg,
                }
            ]
        elif skipped and is_complete:
            state = "done"
            can_run = False
            blockers = []
        elif uncertain_list:
            state = "uncertain"
            can_run = False
            blockers = [
                {
                    "code": "uncertain_confirmation_required",
                    "message": t(
                        "Có yêu cầu AI trước đó chưa rõ kết quả và có thể đã tính phí. Cần xác nhận rõ trước khi gửi lại."
                    ),
                    "phase": phase_id,
                    "items": uncertain_list,
                },
                *blockers,
            ]
        elif is_complete:
            state = "done"
            can_run = False
        elif blockers:
            state = "blocked"
            can_run = False
        else:
            state = "partial" if done_units > 0 else "pending"
            can_run = True

        entry = {
            "id": phase_id,
            "index": index,
            "label": phase_label(phase_id),
            "state": state,
            "done_units": done_units,
            "total_units": total_units,
            "can_run": can_run,
            "may_incur_ai_cost": may_incur_ai_cost,
            "skipped": skipped,
            "blockers": blockers,
        }
        phases.append(entry)
        phase_map[phase_id] = entry

    # Phase 1: analyze (always allowed independent of commercial audio/export eligibility)
    p1_blockers: list[dict[str, Any]] = []
    if unconfirmed_volume_ids and not analyze_complete:
        p1_blockers.append(_source_confirmation_blocker(unconfirmed_volume_ids))
    if dialogue_issues:
        p1_blockers.append(_dialogue_blocker(dialogue_issues))
    p1_needs_ai = not analyze_complete
    if p1_needs_ai:
        setup1 = missing_setup_info(readiness_report, which_fn, need_ai=True, need_tts=False, need_ffmpeg=False)
        if setup1 is not None:
            p1_blockers.append(setup1)
    _finalize_phase("analyze", 1, analyzed_done, total_chapters, analyze_complete, p1_needs_ai, p1_blockers)

    # Phase 2: translate (skipped with 0 AI cost in original mode; always independent of commercial audio eligibility)
    p2_blockers: list[dict[str, Any]] = []
    if all_original:
        _finalize_phase("translate", 2, 0, 0, translate_complete, False, [], skipped=True)
    else:
        if unconfirmed_volume_ids and not translate_complete:
            p2_blockers.append(_source_confirmation_blocker(unconfirmed_volume_ids))
        if dialogue_issues:
            p2_blockers.append(_dialogue_blocker(dialogue_issues))
        elif not analyze_complete:
            p2_blockers.append(
                {
                    "code": "prerequisite_incomplete",
                    "required_phase": "analyze",
                    "message": t("Cần hoàn tất bước 1. Phân tích trước khi dịch."),
                }
            )
        p2_needs_ai = not translate_complete
        if p2_needs_ai:
            setup2 = missing_setup_info(readiness_report, which_fn, need_ai=True, need_tts=False, need_ffmpeg=False)
            if setup2 is not None:
                p2_blockers.append(setup2)
        _finalize_phase("translate", 2, translated_done, foreign_total, translate_complete, p2_needs_ai, p2_blockers)

    # Phase 3: assign_voices
    p3_blockers: list[dict[str, Any]] = []
    if unconfirmed_volume_ids and not voices_complete:
        p3_blockers.append(_source_confirmation_blocker(unconfirmed_volume_ids))
    if dialogue_issues:
        p3_blockers.append(_dialogue_blocker(dialogue_issues))
    elif not analyze_complete:
        p3_blockers.append(
            {
                "code": "prerequisite_incomplete",
                "required_phase": "analyze",
                "message": t("Cần hoàn tất bước 1. Phân tích để có danh sách nhân vật trước khi gán giọng."),
            }
        )
    if commercial_engine_blocked and commercial_policy is not None and not voices_complete:
        p3_blockers.append(_commercial_blocker(commercial_policy))
    is_series = len(project.volumes()) > 1
    p3_needs_assign = not voices_complete
    if is_series and analyze_complete:
        has_unassigned_role = any(role not in assignments for role in required_roles)
        has_series_invalid = any(
            role in assignments
            and (
                not assignments[role][1]
                or (bool(tts_identity) and assignments[role][0] != tts_identity)
                or (catalog_loaded and assignments[role][1] not in valid_base_ids)
            )
            for role in required_roles
        )
        p3_may_cost = bool(
            p3_needs_assign
            and voice_strategy == "ai"
            and has_unassigned_role
            and not has_series_invalid
        )
    else:
        p3_may_cost = bool(p3_needs_assign and voice_strategy == "ai")
    if p3_needs_assign:
        setup3 = missing_setup_info(
            readiness_report,
            which_fn,
            need_ai=p3_may_cost,
            need_tts=True,
            need_ffmpeg=False,
        )
        if setup3 is not None:
            p3_blockers.append(setup3)
    _finalize_phase(
        "assign_voices",
        3,
        assigned_valid_count if analyze_complete else 0,
        roles_total if analyze_complete else 0,
        voices_complete,
        p3_may_cost,
        p3_blockers,
    )

    # Phase 4: synthesize_audio (0 AI cost!)
    p4_blockers: list[dict[str, Any]] = []
    if unconfirmed_volume_ids and not synthesize_complete:
        p4_blockers.append(_source_confirmation_blocker(unconfirmed_volume_ids))
    if dialogue_issues:
        p4_blockers.append(_dialogue_blocker(dialogue_issues))
    elif not analyze_complete:
        p4_blockers.append(
            {
                "code": "prerequisite_incomplete",
                "required_phase": "analyze",
                "message": t("Cần hoàn tất bước 1. Phân tích trước khi tạo audio."),
            }
        )
    elif not translate_complete:
        p4_blockers.append(
            {
                "code": "prerequisite_incomplete",
                "required_phase": "translate",
                "message": t("Cần hoàn tất bước 2. Dịch trước khi tạo audio."),
            }
        )
    elif not voices_complete and not synthesize_complete:
        p4_blockers.append(
            {
                "code": "prerequisite_incomplete",
                "required_phase": "assign_voices",
                "message": t("Cần hoàn tất bước 3. Gán giọng hợp lệ cho mọi vai trước khi tạo audio."),
            }
        )
    if commercial_audio_blocked and commercial_policy is not None and not synthesize_complete:
        p4_blockers.append(_commercial_blocker(commercial_policy))
    if not synthesize_complete:
        setup4 = missing_setup_info(readiness_report, which_fn, need_ai=False, need_tts=True, need_ffmpeg=True)
        if setup4 is not None:
            p4_blockers.append(setup4)
    _finalize_phase("synthesize_audio", 4, audio_done, total_chapters, synthesize_complete, False, p4_blockers)

    # Phase 5: merge_export (0 AI cost, 0 TTS!)
    p5_blockers: list[dict[str, Any]] = []
    if not merge_complete:
        if unconfirmed_volume_ids:
            p5_blockers.append(_source_confirmation_blocker(unconfirmed_volume_ids))
        if not synthesize_complete:
            p5_blockers.append(
                {
                    "code": "prerequisite_incomplete",
                    "required_phase": "synthesize_audio",
                    "message": t("Cần tạo đủ MP3 cho mọi chương trong phạm vi trước khi ghép audio."),
                }
            )
        if commercial_export_blocked and commercial_policy is not None:
            p5_blockers.append(_commercial_blocker(commercial_policy))
        setup5 = missing_setup_info(readiness_report, which_fn, need_ai=False, need_tts=False, need_ffmpeg=True)
        if setup5 is not None:
            p5_blockers.append(setup5)
    _finalize_phase(
        "merge_export",
        5,
        1 if merge_complete else 0,
        1 if total_chapters > 0 else 0,
        merge_complete,
        False,
        p5_blockers,
    )

    next_phase = next((p["id"] for p in phases if p["state"] != "done"), None)
    finished = bool(scoped_included) and next_phase is None
    needs_chat_any = any(bool(p["may_incur_ai_cost"]) for p in phases if p["state"] != "done")

    return PipelinePlan(
        supports_pipeline=supports_pipeline,
        scoped_all=scoped_all,
        scoped_included=scoped_included,
        dialogue_issues=dialogue_issues,
        dialogue_issues_by_chapter=dialogue_by_chapter,
        uncertain_items=uncertain_items,
        uncertain_by_phase=uncertain_by_phase,
        phases=phases,
        phase_map=phase_map,
        next_phase=next_phase,
        finished=finished,
        needs_chat_any=needs_chat_any,
        scope_revision=scope_revision,
        chapter_analyzed=chapter_analyzed,
        chapter_translated=chapter_translated,
        chapter_audio_ready=chapter_audio_own,
        edition_mode=edition_mode,
        edition_purpose=effective_purpose,
        chapter_is_original=chapter_is_original,
        unconfirmed_volume_ids=unconfirmed_volume_ids,
    )
