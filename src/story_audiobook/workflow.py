"""Script+voices, translation review, and MP3 rendering with explicit review gates."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from .audio import merge_chapters
from .backend import Runner, UncertainError
from .chat_client import ChatClient
from .local_tts import TtsConfig, TtsSession, Voice, fast_voice_catalog, model_identity, save_cached_voices
from .registry import SYSTEM_ROLES, SYSTEM_TO_ROLE
from .script_pipeline import validate_chapter, voice_role_for_span
from .store import Chapter, Project
from .voice_selection import has_uncertain_voice, propose_voices
from .volume_prescan import volume_characters

__all__ = [
    'AddressReviewRequired',
    'PausedError',
    'approve_phase',
    'invalidate_phases',
    'phase_state',
    'prepare_book',
    'render_book',
    'requeue_stale_translations',
    'review_count',
    'selected_chapters',
    'translate_book',
    'voice_roles',
]

TARGET = 'vi'
EXPORT_NAME = 'ban-dich.vi.txt'
_EXPORT_KEY = 'quick_export_sha256'


class PausedError(RuntimeError):
    """The user paused the pipeline; completed work is kept."""


class AddressReviewRequired(PausedError):
    """Interactive Quick was configured to let the user set address preferences."""


def requeue_stale_translations(project: Project) -> None:
    with project.db:
        project.db.execute(
            """UPDATE chapter_runs SET state='pending'
               WHERE chapter IN (SELECT id FROM active_chapters)
               AND kind='translate' AND version=? AND state='done' AND EXISTS (
                   SELECT 1 FROM spans s
                   JOIN translations t ON t.span = s.id AND t.language = chapter_runs.version
                   WHERE s.chapter = chapter_runs.chapter AND t.stale = 1 AND t.edited IS NULL
               )""",
            (TARGET,),
        )


def included_chapters(chapters: list[Chapter], volume_id: int | None) -> list[Chapter]:
    return [c for c in chapters if (volume_id is None or c.volume_id == volume_id) and c.included and c.text.strip()]


def voice_roles(project: Project, volume_id: int | None = None) -> dict[str, str]:
    """Use the same code-owned POV binding for voice assignment and synthesis."""
    labels = {role: SYSTEM_ROLES[sid] for sid, role in SYSTEM_TO_ROLE.items()}
    labels.update({f'character:{i}': name for i, name, _ in project.characters()})
    chapters = included_chapters(project.chapters(), volume_id)
    used = {voice_role_for_span(project, span)
            for chapter in chapters for span in project.spans(chapter.id) if span.text.strip()}
    identities = {identity for volume in {chapter.volume_id for chapter in chapters}
                  for identity in volume_characters(project, volume)}
    used.update(f'character:{character}' for character, identity in project.db.execute(
        'SELECT id,public_id FROM characters') if identity in identities)
    return {key: label for key, label in labels.items() if key in used}


def review_count(project: Project, volume_id: int | None = None) -> int:
    scope = 'AND c.volume_id=? ' if volume_id is not None else ''
    params: tuple[object, ...] = (volume_id,) if volume_id is not None else ()
    count, = project.db.execute(
        f'''SELECT COUNT(*)
            FROM spans s JOIN active_chapters c ON c.id=s.chapter
            WHERE c.included AND trim(c.text, char(9,10,13,32))<>'' {scope}
              AND trim(substr(c.text, s.start+1, s.end-s.start), char(9,10,13,32))<>''
              AND (s.role IN ('review','unknown') OR EXISTS (
                  SELECT 1 FROM script_warnings w
                  WHERE w.chapter=s.chapter AND w.start<s.end AND w.end>s.start
              ))''',
        params,
    ).fetchone()
    return int(count)


def selected_chapters(project: Project, volume_id: int | None = None,
                      chapter_id: int | None = None) -> list[Chapter]:
    chapters = included_chapters(project.chapters(), volume_id)
    if chapter_id is None:
        return chapters
    chosen = [c for c in chapters if c.id == chapter_id]
    if not chosen:
        raise ValueError('Chương đã chọn không hợp lệ, chưa bật hoặc không thuộc tập đang chọn.')
    return chosen


def _check_phase(phase: int) -> None:
    if phase not in {1, 2, 3}:
        raise ValueError('Giai đoạn không hợp lệ.')


def _phase_markers(project: Project, phase: int, chapters: list[Chapter]) -> dict[int, str]:
    if not chapters:
        return {}
    ids = [c.id for c in chapters]
    marks = dict(project.db.execute(
        f"SELECT chapter, state FROM chapter_runs WHERE kind='phase' AND version=? "
        f"AND chapter IN ({','.join('?' * len(ids))})",
        (str(phase), *ids),
    ).fetchall())
    return {cid: marks.get(cid, 'pending') for cid in ids}


def _set_phase_markers(project: Project, phase: int, chapters: list[Chapter], state: str) -> None:
    if not chapters:
        return
    with project.db:
        project.db.executemany(
            'INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)',
            [(c.id, 'phase', str(phase), state) for c in chapters],
        )


def invalidate_phases(project: Project, phase: int, chapters: list[Chapter]) -> None:
    """Reset phase markers phase..3 to pending for the selected chapters (phase=4 is a no-op)."""
    if phase == 4:
        return
    _check_phase(phase)
    if not chapters:
        return
    with project.db:
        project.db.executemany(
            'INSERT OR REPLACE INTO chapter_runs VALUES (?,?,?,?)',
            [(c.id, 'phase', str(p), 'pending') for c in chapters for p in range(phase, 4)],
        )
    if phase == 1:
        project.set_setting('quick_voice_approved', '0')
        for vid in {c.volume_id for c in chapters}:
            if project.db.execute('SELECT 1 FROM active_chapters WHERE volume_id=?', (vid,)).fetchone():
                project.set_setting(voice_approval_key(project, vid), '0')


def uncertain_work(
    project: Project,
    chapters: list[Chapter],
    kinds: tuple[tuple[str, str], ...] = (('prescan', ''), ('script', TARGET), ('script_translation', TARGET),
                                         ('reconcile', TARGET), ('analyze', ''), ('scene', ''),
                                         ('translate', TARGET), ('address', TARGET)),
) -> set[tuple[int, str, str, int]]:
    keys: set[tuple[int, str, str, int]] = set()
    for chapter in chapters:
        for kind, version in kinds:
            rows = project.db.execute('''SELECT unit FROM work WHERE chapter=? AND kind=?
                AND version=? AND state='uncertain' ''', (chapter.id, kind, version)).fetchall()
            keys.update((chapter.id, kind, version, unit) for (unit,) in rows)
    if ('prescan', '') in kinds:
        for volume in {chapter.volume_id for chapter in chapters}:
            keys.update(tuple(row) for row in project.db.execute('''SELECT w.chapter,w.kind,w.version,w.unit
                FROM work w JOIN active_chapters c ON c.id=w.chapter
                WHERE c.volume_id=? AND w.kind='prescan' AND w.state='uncertain' ''', (volume,)))
    return keys


def needs_scene(project: Project, chapter: int) -> bool:
    return (project.status(chapter, 'scene', '') == 'uncertain'
            or bool(project.db.execute(
                "SELECT 1 FROM spans WHERE chapter=? AND trim(speaker_id)='' LIMIT 1", (chapter,)
            ).fetchone()))


def _voices_ready(project: Project, volume_id: int | None, engine: str) -> bool:
    if has_uncertain_voice(project, TARGET, volume_id):
        return False
    return voice_roles(project, volume_id).keys() <= project.voice_assignments(TARGET, engine).keys()


def _chapter_actual_ok(project: Project, chapter: Chapter, phase: int, *,
                       voices_ok: bool = True) -> bool:
    if phase == 1:
        return voices_ok and project.status(chapter.id, 'analyze', '') == 'done' and not needs_scene(project, chapter.id)
    if phase == 2:
        return (
            project.status(chapter.id, 'analyze', '') == 'done'
            and not needs_scene(project, chapter.id)
            and project.status(chapter.id, 'translate', TARGET) == 'done'
        )
    return project.status(chapter.id, 'translate', TARGET) == 'done' and project.audio_current(chapter.id, TARGET)


def phase_state(project: Project, phase: int, volume_id: int | None = None, *, engine: str) -> str:
    """Return aggregated 'pending', 'done', or 'approved' for included chapters."""
    _check_phase(phase)
    chapters = included_chapters(project.chapters(), volume_id)
    if not chapters:
        return 'pending'
    marks = _phase_markers(project, phase, chapters)
    voices_ok = _voices_ready(project, volume_id, engine) if phase == 1 else True
    states = [
        marks[c.id]
        if marks[c.id] in {'done', 'approved'}
        and _chapter_actual_ok(project, c, phase, voices_ok=voices_ok)
        else 'pending'
        for c in chapters
    ]
    if any(state == 'pending' for state in states):
        return 'pending'
    if any(state == 'done' for state in states):
        return 'done'
    return 'approved'


def approve_phase(project: Project, phase: int, volume_id: int | None = None, *, engine: str) -> None:
    """Validate prerequisite/phase work and mark phase approved across included chapters."""
    _check_phase(phase)
    chapters = included_chapters(project.chapters(), volume_id)
    if not chapters:
        raise ValueError('Chưa có chương nào được chọn để duyệt.')
    marks = _phase_markers(project, phase, chapters)
    if any(marks[c.id] not in {'done', 'approved'} for c in chapters):
        messages = {
            1: 'Chưa hoàn tất phân tích và phân vai giọng đọc để duyệt.',
            2: 'Chưa hoàn tất dịch để duyệt.',
            3: 'Chưa hoàn tất tạo MP3 để duyệt.',
        }
        raise ValueError(messages[phase])
    if phase == 1:
        if any(project.status(c.id, 'analyze', '') != 'done' for c in chapters):
            raise ValueError('Sách còn phần chưa phân tích xong.')
        for chapter in chapters:
            validate_chapter(project, chapter.id, 'original')
        if has_uncertain_voice(project, TARGET, volume_id):
            raise ValueError('Còn yêu cầu phân vai giọng chưa xác nhận.')
        roles = voice_roles(project, volume_id)
        assignments = project.voice_assignments(TARGET, engine)
        missing = [label for role, label in roles.items() if role not in assignments]
        if missing:
            raise ValueError('Còn vai chưa có giọng đọc: ' + ', '.join(missing[:8]))
        _set_phase_markers(project, 1, chapters, 'approved')
        project.set_setting(voice_approval_key(project, volume_id), '1')
        return
    if phase_state(project, 1, volume_id, engine=engine) != 'approved':
        raise ValueError('Duyệt phân tích và phân vai giọng đọc trước khi duyệt bước tiếp theo.')
    if phase == 2:
        pending = [c.title for c in chapters if project.status(c.id, 'translate', TARGET) != 'done']
        if pending:
            raise ValueError('Bản dịch còn thiếu hoặc cần xem lại: ' + ', '.join(pending[:8]))
        for chapter in chapters:
            validate_chapter(project, chapter.id, TARGET)
        _set_phase_markers(project, 2, chapters, 'approved')
        return
    if phase_state(project, 2, volume_id, engine=engine) != 'approved':
        raise ValueError('Duyệt bản dịch trước khi duyệt MP3.')
    missing = [c.title for c in chapters if not project.audio_current(c.id, TARGET)]
    if missing:
        raise ValueError('MP3 còn thiếu hoặc đã cũ: ' + ', '.join(missing[:8]))
    _set_phase_markers(project, 3, chapters, 'approved')


def _prefixed(index: int, total: int, title: str,
              progress: Callable[[str], None]) -> Callable[[str], None]:
    def emit(message: str) -> None:
        progress(f'{index}/{total} · {title} · {message}')
    return emit


def voice_approval_key(project: Project, volume_id: int | None) -> str:
    if volume_id is None:
        return 'quick_voice_approved'
    chapter = project.db.execute('SELECT min(id) FROM active_chapters WHERE volume_id=?', (volume_id,)).fetchone()[0]
    if chapter is None:
        raise ValueError('Tập đã chọn không có chương.')
    return f'quick_voice_approved:{chapter}'


def _run_analysis(project: Project, pending: list[Chapter], chat: ChatClient | None,
                  retry_uncertain: bool, pause: Callable[[], bool],
                  progress: Callable[[str], None], before_translate: Callable[[int], None] | None = None) -> None:
    if not pending:
        return
    if chat is None:
        raise ValueError('Sách còn phần chưa phân tích; cần máy chủ đã cấp quyền.')
    retry = uncertain_work(project, pending) if retry_uncertain else False
    Runner(project).analyze_chapters(pending, chat, retry, pause, progress, before_translate=before_translate)
    if pause():
        raise PausedError('Đã tạm dừng quá trình chuẩn bị sách.')

def _chapter_roles(project: Project, chapter_id: int) -> set[str]:
    return {voice_role_for_span(project, span) for span in project.spans(chapter_id) if span.text.strip()}


def _sync_other_phases(
    project: Project,
    chosen: list[Chapter],
    before_spans: dict[int, list[tuple[int, str, int | None]]],
    before_roles: dict[int, set[str]],
    before_voices: dict[str, tuple[str, str, bool]],
    engine: str,
) -> None:
    chosen_ids = {c.id for c in chosen}
    others = [c for c in included_chapters(project.chapters(), None) if c.id not in chosen_ids]
    if not others:
        return
    after_voices = project.voice_assignments(TARGET, engine)
    marks1 = _phase_markers(project, 1, others)
    marks2 = _phase_markers(project, 2, others)
    marks3 = _phase_markers(project, 3, others)
    for other in others:
        if project.status(other.id, 'analyze', '') != 'done' or needs_scene(project, other.id):
            invalidate_phases(project, 1, [other])
            continue
        spans_changed = before_spans.get(other.id) != [
            (s.id, s.role, s.character_id) for s in project.spans(other.id)
        ]
        voices_affected = any(
            before_voices.get(role) != after_voices.get(role)
            for role in before_roles.get(other.id, set())
        )
        if (spans_changed or voices_affected) and marks1[other.id] == 'approved':
            _set_phase_markers(project, 1, [other], 'done')
        if spans_changed or project.status(other.id, 'translate', TARGET) != 'done':
            if marks2[other.id] != 'pending' or marks3[other.id] != 'pending':
                invalidate_phases(project, 2, [other])
        elif not project.audio_current(other.id, TARGET):
            if marks3[other.id] != 'pending':
                invalidate_phases(project, 3, [other])


def prepare_book(project: Project, chat: ChatClient | None, tts: TtsConfig | None,
                 progress: Callable[[str], None], pause: Callable[[], bool],
                 retry_uncertain: bool = False, *, volume_id: int | None = None,
                 chapter_id: int | None = None, restart: bool = False,
                 voice_cache_path: Path | None = None) -> list[Voice]:
    """Run the chapter passes, then assign existing voices before review."""
    if tts is None:
        raise ValueError('Chọn model và runtime TTS trước.')
    all_scope = included_chapters(project.chapters(), volume_id)
    if not all_scope:
        raise ValueError('Chưa có chương nào được chọn để chuẩn bị sách.')
    chosen = selected_chapters(project, volume_id, chapter_id)
    pending_analysis = chosen if restart else [
        c for c in chosen
        if project.status(c.id, 'analyze', '') != 'done' or needs_scene(project, c.id)
    ]
    if pending_analysis and chat is None:
        raise ValueError('Sách còn phần chưa phân tích; cần máy chủ đã cấp quyền.')
    if pending_analysis and chat is not None and not project.has_consent(chat.config.base_url):
        raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')

    if (pending_analysis and project.setting('conversion_mode') != 'quick' and project.setting('goal_mode') != '1'
            and project.setting('quick_manual_address') == '1'
            and project.setting('quick_address_reviewed') != '1'):
        raise AddressReviewRequired('Xem quy tắc xưng hô đã lưu trước khi dịch và phân đoạn.')
    if restart and not retry_uncertain and uncertain_work(project, chosen):
        raise UncertainError('Yêu cầu trước có thể đã tính phí. Xác nhận trước khi gửi lại.')
    if pause():
        raise PausedError('Đã tạm dừng quá trình chuẩn bị sách.')
    identity = model_identity(tts)
    before_marks = _phase_markers(project, 1, chosen)
    chosen_ids = {c.id for c in chosen}
    other_chapters = [c for c in included_chapters(project.chapters(), None) if c.id not in chosen_ids]
    before_other_spans = {
        c.id: [(s.id, s.role, s.character_id) for s in project.spans(c.id)]
        for c in other_chapters
    }
    before_other_roles = {c.id: _chapter_roles(project, c.id) for c in other_chapters}
    before_voices = project.voice_assignments(TARGET, tts.engine)
    if restart and chapter_id is None:
        from .volume_state import reset_volume

        for volume in sorted({c.volume_id for c in chosen}, reverse=True):
            reset_volume(project, volume)
    if restart:
        invalidate_phases(project, 1, chosen)
        project.set_setting(voice_approval_key(project, volume_id), '0')
        with project.db:
            if chapter_id is None:
                for volume in sorted({c.volume_id for c in chosen}):
                    project.db.execute(
                        "UPDATE volume_prescans SET state='pending',result='' WHERE volume_id=? AND run_number IN "
                        "(SELECT number FROM volume_runs WHERE volume_id=? AND active) AND (state!='uncertain' OR ?)",
                        (volume, volume, retry_uncertain),
                    )
                    project.db.execute(
                        "UPDATE work SET state='pending' WHERE kind='prescan' AND state!='uncertain' "
                        "AND chapter IN (SELECT id FROM active_chapters WHERE volume_id=?)",
                        (volume,),
                    )
            for c in chosen:
                project.db.execute(
                    "UPDATE chapter_runs SET state='pending' WHERE chapter=? AND kind IN ('analyze','scene','translate')",
                    (c.id,),
                )
                project.db.execute(
                    "UPDATE work SET state='pending', fingerprint='' "
                    "WHERE chapter=? AND kind IN ('analyze','scene','translate','script','script_translation','reconcile') AND state!='uncertain'",
                    (c.id,),
                )
                project.db.execute(
                    '''DELETE FROM scene_results WHERE span IN (
                       SELECT s.id FROM spans s WHERE s.chapter=? AND s.manual=0 AND s.addressee_manual=0
                       AND NOT EXISTS (SELECT 1 FROM translations t WHERE t.span=s.id AND t.edited IS NOT NULL))''',
                    (c.id,),
                )
                project.db.execute('DELETE FROM script_chunks WHERE chapter=? AND version=?', (c.id, TARGET))
    else:
        if pending_analysis:
            invalidate_phases(project, 1, pending_analysis)
        if pending_analysis or phase_state(project, 1, volume_id, engine=tts.engine) != 'approved':
            project.set_setting(voice_approval_key(project, volume_id), '0')

    catalog: list[Voice] | None = None

    def cast(roles: dict[str, str], scope: int | None) -> None:
        nonlocal catalog
        if pause():
            raise PausedError('Đã tạm dừng phân vai giọng đọc.')
        if catalog is None:
            cached = fast_voice_catalog(tts, TARGET, cache_path=voice_cache_path)
            if cached is not None:
                catalog = cached
            else:
                progress('Đang nạp danh mục giọng tiếng Việt…')
                with TtsSession(tts) as session:
                    catalog = session.voices(TARGET)
                save_cached_voices(voice_cache_path, tts, TARGET, catalog)
            if not catalog:
                raise ValueError('Chưa có giọng tiếng Việt. Chuẩn bị thư viện giọng trong Phân vai trước khi chạy sách.')
        progress('Đang đề xuất giọng đọc…')
        propose_voices(project, TARGET, identity, catalog, roles, chat=chat, pause=pause,
                       progress=progress, retry_uncertain=retry_uncertain, volume_id=scope)
        if pause():
            raise PausedError('Đã tạm dừng phân vai giọng đọc.')

    def cast_prescanned(volume: int) -> None:
        identities = set(volume_characters(project, volume))
        roles = {f'character:{character}': name for character, name, public in project.db.execute(
            'SELECT id,name,public_id FROM characters') if public in identities}
        if roles:
            cast(roles, volume)

    _run_analysis(project, pending_analysis, chat, retry_uncertain, pause, progress, cast_prescanned)
    if pause():
        raise PausedError('Đã tạm dừng quá trình chuẩn bị sách.')
    for chapter in chosen:
        validate_chapter(project, chapter.id, 'original')
    cast(voice_roles(project, volume_id), volume_id)

    voices_changed = project.voice_assignments(TARGET, tts.engine) != before_voices
    if voices_changed:
        project.set_setting(voice_approval_key(project, volume_id), '0')
    mark_done = [
        c for c in chosen
        if restart or voices_changed or before_marks[c.id] != 'approved' or c in pending_analysis
    ]
    _set_phase_markers(project, 1, mark_done, 'done')
    _sync_other_phases(project, chosen, before_other_spans, before_other_roles, before_voices, tts.engine)
    assert catalog is not None
    return catalog


def translate_book(project: Project, chat: ChatClient | None,
                   progress: Callable[[str], None], pause: Callable[[], bool],
                   retry_uncertain: bool = False, *, engine: str, volume_id: int | None = None,
                   chapter_id: int | None = None, restart: bool = False) -> None:
    """Validate/review the generated translation, or rerun the chapter passes on request."""
    all_scope = included_chapters(project.chapters(), volume_id)
    if not all_scope:
        raise ValueError('Chưa có chương nào được chọn để dịch.')
    chosen = selected_chapters(project, volume_id, chapter_id)
    if phase_state(project, 1, volume_id, engine=engine) != 'approved':
        raise ValueError('Duyệt phân vai giọng đọc và phân tích trước khi dịch.')

    pending_chapters = chosen if restart else [
        c for c in chosen if project.status(c.id, 'translate', TARGET) != 'done'
    ]
    manual_gate = (
        project.setting('goal_mode') != '1'
        and project.setting('conversion_mode') != 'quick'
        and project.setting('quick_manual_address') == '1'
        and project.setting('quick_address_reviewed') != '1'
    )
    if pending_chapters and manual_gate:
        raise AddressReviewRequired('Đặt cách xưng hô trước khi dịch.')
    if pending_chapters and chat is None:
        raise ValueError('Sách còn phần chưa dịch; cần máy chủ đã cấp quyền.')
    if pending_chapters and chat is not None and not project.has_consent(chat.config.base_url):
        raise ValueError('Cần cấp quyền gửi nội dung đến đúng địa chỉ máy chủ trước.')

    if restart and not retry_uncertain and uncertain_work(project, chosen):
        raise UncertainError('Yêu cầu trước có thể đã tính phí. Xác nhận trước khi gửi lại.')
    if pause():
        raise PausedError('Đã tạm dừng quá trình dịch.')
    before_marks = _phase_markers(project, 2, chosen)
    if restart:
        invalidate_phases(project, 2, chosen)
        with project.db:
            for c in chosen:
                project.db.execute(
                    'UPDATE chapter_runs SET state=? WHERE chapter=? AND kind=? AND version=?',
                    ('pending', c.id, 'translate', TARGET),
                )
                project.db.execute(
                    '''UPDATE translations SET stale=1
                       WHERE language=? AND edited IS NULL
                       AND span IN (SELECT id FROM spans WHERE chapter=?)''',
                    (TARGET, c.id),
                )
                project.db.execute(
                    "UPDATE work SET state='pending', fingerprint='' "
                    "WHERE chapter=? AND kind IN ('translate','script','script_translation','reconcile') AND version=? AND state!='uncertain'",
                    (c.id, TARGET),
                )
                project.db.execute('DELETE FROM script_chunks WHERE chapter=? AND version=?', (c.id, TARGET))
                project.db.execute(
                    'UPDATE audio SET current=0 WHERE chapter=? AND version=?',
                    (c.id, TARGET),
                )
    elif pending_chapters:
        invalidate_phases(project, 2, pending_chapters)

    retry = uncertain_work(project, chosen) if retry_uncertain else False
    if pending_chapters:
        assert chat is not None
        Runner(project).analyze_chapters(
            pending_chapters, chat, retry, pause, progress,
            version=TARGET, run_kind='translate', run_version=TARGET,
        )
    for chapter in chosen:
        if pause() or project.status(chapter.id, 'translate', TARGET) != 'done':
            raise PausedError('Đã tạm dừng quá trình dịch.')
        validate_chapter(project, chapter.id, TARGET)
        if restart or chapter in pending_chapters or before_marks[chapter.id] != 'approved':
            _set_phase_markers(project, 2, [chapter], 'done')
    if not _voices_ready(project, volume_id, engine):
        invalidate_phases(project, 1, chosen)
        raise ValueError('Kịch bản có vai mới. Chuẩn bị và duyệt phân vai trước khi tiếp tục.')


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def quick_export_name(project: Project) -> str:
    return 'ban-dich-bo.vi.txt' if any(v.id > 1 for v in project.volumes()) else EXPORT_NAME


def _export(project: Project, progress: Callable[[str], None]) -> None:
    name = quick_export_name(project)
    path = project.output_root / name
    key = _EXPORT_KEY if name == EXPORT_NAME else 'series_export_sha256'
    recorded = project.setting(key)
    if path.is_file() and _digest(path) != recorded:
        progress(f'Giữ nguyên {name} vì tệp đã được sửa tay.')
        return
    Runner(project).export_translation(TARGET, path)
    project.set_setting(key, _digest(path))


def render_book(project: Project, tts: TtsConfig | None, progress: Callable[[str], None],
                pause: Callable[[], bool], *, volume_id: int | None = None,
                restart: bool = False) -> None:
    """Render approved chapters; only export a book-wide TXT for a complete scope."""
    if tts is None:
        raise ValueError('Chọn model và runtime TTS trước.')
    chapters = included_chapters(project.chapters(), volume_id)
    if not chapters:
        raise ValueError('Chưa có chương nào được chọn để tạo MP3.')
    if any(needs_scene(project, c.id) for c in chapters):
        raise ValueError('Kịch bản chưa hoàn tất đối soát. Bấm Tiếp tục để chuẩn bị sách.')
    if phase_state(project, 1, volume_id, engine=tts.engine) != 'approved':
        raise ValueError('Duyệt phân vai giọng đọc và phân tích trước khi tạo MP3.')
    if phase_state(project, 2, volume_id, engine=tts.engine) != 'approved':
        raise ValueError('Duyệt bản dịch trước khi tạo MP3.')
    pending = [chapter.title for chapter in chapters
               if project.status(chapter.id, 'translate', TARGET) != 'done']
    if pending:
        raise ValueError('Bản dịch còn thiếu hoặc cần xem lại: ' + ', '.join(pending[:8]))
    for chapter in chapters:
        validate_chapter(project, chapter.id, TARGET)
    output = project.audio_path(chapters[0].id, TARGET).with_name(
        'toan-bo.mp3' if volume_id is None else f'tap-{volume_id:04d}.mp3')

    identity = model_identity(tts)
    roles = voice_roles(project, volume_id)
    assignments = project.voice_assignments(TARGET, tts.engine)
    runner = Runner(project)
    with TtsSession(tts) as session:
        entries = session.voices(TARGET)
        catalog = {voice.id for voice in entries}
        emotions = runner.emotion_voices(entries) if tts.engine == 'omnivoice' else {}
        if not catalog:
            if tts.engine == 'omnivoice':
                raise ValueError('Chưa có giọng OmniVoice tiếng Việt. Tạo hoặc chọn giọng trong Phân vai.')
            raise ValueError('Model này không có giọng tiếng Việt.')
        invalid = [label for role, label in roles.items()
                   if role not in assignments or assignments[role][0] != identity
                   or assignments[role][1] not in catalog]
        if invalid:
            raise ValueError('Còn vai chưa có giọng hợp lệ: ' + ', '.join(invalid))

        if pause():
            raise PausedError('Đã tạm dừng quá trình tạo MP3.')
        if not restart and all(project.audio_export_path(c.id, TARGET, current=True) == output for c in chapters):
            progress(f'MP3 đã có: {output}')
            return
        before_marks = _phase_markers(project, 3, chapters)
        if restart:
            invalidate_phases(project, 3, chapters)
            with project.db:
                for chapter in chapters:
                    project.db.execute(
                        'UPDATE audio SET current=0, fingerprint=? WHERE chapter=? AND version=?',
                        ('', chapter.id, TARGET),
                    )
                    project.db.execute(
                        'UPDATE chapter_runs SET state=? WHERE chapter=? AND kind=? AND version=?',
                        ('pending', chapter.id, 'audio', TARGET),
                    )
        else:
            pending_audio = [c for c in chapters if not project.audio_current(c.id, TARGET)]
            if pending_audio:
                invalidate_phases(project, 3, pending_audio)

        if volume_id is None or len(project.volumes()) == 1:
            _export(project, progress)

        for index, chapter in enumerate(chapters, 1):
            if pause():
                raise PausedError('Đã tạm dừng quá trình tạo MP3.')
            prefix = _prefixed(index, len(chapters), chapter.title, progress)

            def inner(message: str, own: Callable[[str], None] = prefix, title: str = chapter.title) -> None:
                own(message[len(title) + 3:] if message.startswith(f'{title} · ') else message)

            progress(f'{index}/{len(chapters)} · {chapter.title} · Tạo MP3')
            was_current = not restart and project.audio_current(chapter.id, TARGET)
            if restart:
                done = runner.audio_chapter(
                    chapter, TARGET, session, identity, TARGET, catalog, pause,
                    progress=inner, force=True, emotion_voices=emotions)
            else:
                done = runner.audio_chapter(
                    chapter, TARGET, session, identity, TARGET, catalog, pause,
                    progress=inner, emotion_voices=emotions)
            if not done or pause():
                raise PausedError('Đã tạm dừng quá trình tạo MP3.')
            if not project.audio_current(chapter.id, TARGET):
                raise ValueError(f'{chapter.title}: chưa tạo được MP3 hợp lệ.')
            runner.chapter_state(chapter.id, 'audio', TARGET, 'done')
            if restart or not was_current or before_marks[chapter.id] != 'approved':
                _set_phase_markers(project, 3, [chapter], 'done')
    missing = [chapter.title for chapter in chapters
               if not project.audio_current(chapter.id, TARGET)]
    if missing:
        raise ValueError('MP3 còn thiếu: ' + ', '.join(missing[:8]))
    if pause():
        raise PausedError('Đã tạm dừng trước khi ghép MP3 các chương.')
    completed_marks = _phase_markers(project, 3, chapters)
    _set_phase_markers(project, 3, chapters, 'pending')
    runner.merge_audio(chapters, TARGET, volume_id, progress, merge=merge_chapters)
    for state in ('done', 'approved'):
        _set_phase_markers(project, 3, [c for c in chapters if completed_marks[c.id] == state], state)
