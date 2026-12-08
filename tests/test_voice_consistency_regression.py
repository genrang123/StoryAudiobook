"""Regression tests for single-voice-per-actor invariants, POV proof, and saved-data audits."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from story_audiobook.pipeline import backend, workflow
from story_audiobook.speech import local_tts
from story_audiobook.pipeline.backend import Runner
from story_audiobook.chat.chat_client import ChatConfig, MAX_SCHEMA_ATTEMPTS
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.pipeline.quick_audio import find_dialogue_sample
from story_audiobook.projects.registry import internal_id, register_character, resolve_id
from story_audiobook.pipeline.script_pipeline import (
    DialogueNarratorSpeakerError,
    _SCRIPT_SCHEMA,
    audit_saved_scripts,
    prepare_chapter,
    validate_chapter,
    voice_role_for_span,
)
from story_audiobook.pipeline.script_repair import apply_patches, repair_fields, repair_payload
from story_audiobook.pipeline.script_wire import ScriptValidationError, ScriptWire, script_schema
from story_audiobook.projects.series_context import protected_ranges
from story_audiobook.projects.store import AnalysisSpan, Project
from story_audiobook.projects.volume_prescan import chapter_pov, prescan_volume


class _ScriptEndpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')

    def __init__(self, respond, translate=None):
        self.respond = respond
        self.translate = translate
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.translations: dict[tuple[int, int], str] = {}

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload, instruction))
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            if self.translate is not None:
                return self.translate(payload)
            return {
                'translations': [
                    {
                        'id': row['id'],
                        'text_vi': self.translations.get(
                            (row['first'], row['last']),
                            ''.join(
                                s['text'] for s in payload['sentences']
                                if row['first'] <= s['id'] <= row['last']
                            ).strip(),
                        ),
                    }
                    for row in payload['segments']
                ]
            }
        result = self.respond(kind, payload)
        if kind == 'script' and 'segments' in result:
            result = {**result, 'segments': [dict(row) for row in result['segments']]}
            self.translations = {
                (row['first'], row['last']): row.pop('text_vi', 'Bản dịch.')
                for row in result['segments']
            }
        return result


class _PrescanEndpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture', 'json_schema')

    def __init__(self, respond):
        self.respond = respond
        self.calls: list[tuple[str, dict[str, Any], str]] = []

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload, instruction))
        assert kind == 'prescan'
        return self.respond(payload)


def _create_txt_project(project: Project, *texts: str) -> None:
    source = project.root.parent / 'source.txt'
    source.write_text('\n\n'.join(texts), encoding='utf-8')
    project.import_book(
        source,
        [DraftChapter(f'Chương {idx}', text) for idx, text in enumerate(texts, 1)],
    )
    project.allow_endpoint(_ScriptEndpoint.config.base_url)


def _append_epub_volume(project: Project, texts: list[str]) -> int:
    source = project.root.parent / f'vol-{len(project.volumes()) + 1}.epub'
    source.write_bytes(('\n'.join(texts)).encode('utf-8'))
    volume = project.append_volume(
        source,
        [DraftChapter(f'Chương {idx}', text) for idx, text in enumerate(texts, 1)],
    )
    project.allow_endpoint(_PrescanEndpoint.config.base_url)
    return volume


def _make_tts(tmp_path: Path) -> local_tts.TtsConfig:
    model = tmp_path / 'omnivoice-model'
    model.mkdir(exist_ok=True)
    (model / 'config.json').write_text('{}', encoding='utf-8')
    return local_tts.TtsConfig(
        engine='omnivoice',
        python=Path(sys.executable),
        model=model,
        voice_dir=tmp_path / 'voices',
    )


def test_wire_rejects_dialogue_with_system_narrator_across_all_pov_modes():
    protag = 'char_' + 'a' * 32
    friend = 'char_' + 'b' * 32
    roster = [
        {'id': protag, 'canonical_name': 'Trần Minh Quân', 'aliases': [], 'gender': 'male', 'traits': 'Bình tĩnh'},
        {'id': friend, 'canonical_name': 'Lê Thảo Vy', 'aliases': [], 'gender': 'female', 'traits': 'Nhanh nhẹn'},
    ]
    for expected_pov in (
        {'pov_type': 'first_person', 'pov_character_id': protag},
        {'pov_type': 'first_person', 'pov_character_id': None},
        {'pov_type': 'third_person', 'pov_character_id': None},
    ):
        for speaker in ('n', 'SYS_NARRATOR'):
            raw = {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'dialogue', 'speaker_id': speaker, 'text_vi': '“Xin chào.”'},
                ],
                'temp_entities': [],
            }
            with pytest.raises(ScriptValidationError) as exc:
                ScriptWire(roster).script(raw, _SCRIPT_SCHEMA, expected_pov)
            assert exc.value.code == 'identity'
            assert exc.value.path == '/segments/0/speaker_id'


def test_vietnamese_first_person_dialogue_narrator_repairs_and_keeps_single_base_voice_with_emotions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    text = (
        'Tôi bước vào hành lang vắng.\n'
        'Chắc chắn có điều gì đó không ổn.\n'
        '“Tôi sẽ tự giải quyết việc này.”\n'
        '“Đừng làm liều nữa!”\n'
        'Lê Thảo Vy nhắc: “Cậu cẩn thận đấy.”'
    )
    tts = _make_tts(tmp_path)
    spoken: list[tuple[str, str, str]] = []
    catalog = [
        local_tts.Voice('quan_base', 'Quân', 'vi'),
        local_tts.Voice('quan_angry', 'Quân (tức giận)', 'vi', base_voice_id='quan_base', emotion='angry'),
        local_tts.Voice('quan_neutral', 'Quân (trung tính)', 'vi', base_voice_id='quan_base', emotion='neutral'),
        local_tts.Voice('vy_base', 'Vy', 'vi'),
        local_tts.Voice('narrator_base', 'Người kể ngoài', 'vi'),
    ]
    base_by_voice = {v.id: (v.base_voice_id or v.id) for v in catalog}

    class FakeSession:
        def __init__(self, config):
            assert config == tts

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def voices(self, language):
            return catalog

        def synthesize_batch(self, clips):
            for value, voice, language, output in clips:
                spoken.append((value.strip(), voice, language))
                output.write_bytes(b'WAV')

    def fake_encode(clips, output: Path, *, pauses_ms=None):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'ID3-MP3')

    monkeypatch.setattr(backend, 'TtsSession', FakeSession)
    monkeypatch.setattr(backend, 'encode_chapter', fake_encode)

    with Project(tmp_path / 'vn-book', create=True) as project:
        _create_txt_project(project, text)
        with project.db:
            quan = register_character(project, 'Trần Minh Quân', gender='male')
            vy = register_character(project, 'Lê Thảo Vy', gender='female')
            project.db.execute('INSERT INTO chapter_povs VALUES (?,?,?)', (1, 'first_person', quan))

        def respond(kind, payload):
            assert kind == 'script'
            if 'allowed_fields' in payload:
                assert payload['allowed_fields'] == {'/segments/2/speaker_id': 'n'}
                assert 'speaker_rules' in payload
                assert 'text_vi' not in json.dumps(payload, ensure_ascii=False)
                quan_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Trần Minh Quân')
                return {'patches': [{'path': '/segments/2/speaker_id', 'value': quan_code}]}
            quan_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Trần Minh Quân')
            vy_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Lê Thảo Vy')
            s = payload['sentences']
            rows = [
                {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': s[0]['text'].strip()},
                {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': 'n', 'text_vi': s[1]['text'].strip()},
                # Buggy initial output: dialogue spoken by narrator tagged with 'n'
                {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': 'n', 'emotion': 'neutral',
                 'addressee_kind': 'character', 'addressee_id': vy_code, 'text_vi': s[2]['text'].strip()},
                {'first': 4, 'last': 4, 'type': 'dialogue', 'speaker_id': quan_code, 'emotion': 'angry',
                 'addressee_kind': 'character', 'addressee_id': vy_code, 'text_vi': s[3]['text'].strip()},
                {'first': 5, 'last': len(s), 'type': 'dialogue', 'speaker_id': vy_code, 'emotion': 'neutral',
                 'addressee_kind': 'character', 'addressee_id': quan_code,
                 'text_vi': ''.join(row['text'] for row in s[4:]).strip()},
            ]
            return {'segments': rows, 'temp_entities': []}

        endpoint = _ScriptEndpoint(respond)
        assert prepare_chapter(project, project.chapters()[0], endpoint)
        assert [k for k, _, _ in endpoint.calls] == ['script', 'script', 'script_translation']
        spans = project.spans(1, 'vi')
        assert [s.speaker_id for s in spans] == [quan, quan, quan, quan, vy]
        roles = workflow.voice_roles(project)
        assert set(roles) == {f'character:{internal_id(project, quan)}', f'character:{internal_id(project, vy)}'}
        assert 'narrator' not in roles

        identity = local_tts.model_identity(tts)
        project.set_voice('vi', 'narrator', identity, 'narrator_base', True)
        project.set_voice('vi', f'character:{internal_id(project, quan)}', identity, 'quan_base', True)
        project.set_voice('vi', f'character:{internal_id(project, vy)}', identity, 'vy_base', True)
        Runner(project).run('audio', 'vi', 1, tts=tts)

        # Verify single base timbre per actor; angry emotion variant on dialogue is valid and shares quan_base.
        by_text = {t: v for t, v, _ in spoken}
        assert 'narrator_base' not in {v for _, v, _ in spoken}
        quan_voices = [
            by_text[s.translation.strip()]
            for s in spans[:4]
            if s.translation is not None
        ]
        assert {base_by_voice[v] for v in quan_voices} == {'quan_base'}
        assert 'quan_angry' in quan_voices
        assert base_by_voice[by_text[spans[4].translation.strip()]] == 'vy_base'


@pytest.mark.parametrize('line,lang_note', [
    ('“Nguyễn Hoàng Nam, vui lòng lên phòng hội đồng ngay.”', 'vi'),
    ('“Elena Vance, please report to the east hall.”', 'en'),
    ('「佐藤健太、職員室まで来てください。」', 'ja'),
])
def test_announcement_addressing_pov_never_auto_assigns_pov_or_guesses_gender(
    tmp_path: Path, line: str, lang_note: str,
):
    text = f'Tôi ngồi im nghe Phát Thanh Viên gọi qua loa.\n{line}\n“Tôi hiểu rồi.”'
    with Project(tmp_path / f'book-{lang_note}', create=True) as project:
        _create_txt_project(project, text)
        with project.db:
            pov_char = register_character(project, 'Người Kể Chính', gender='male')
            announcer = register_character(project, 'Phát Thanh Viên', gender='female')
            project.db.execute('INSERT INTO chapter_povs VALUES (?,?,?)', (1, 'first_person', pov_char))

        repair_attempts = 0

        def respond(kind, payload):
            nonlocal repair_attempts
            assert kind == 'script'
            if 'allowed_fields' in payload:
                repair_attempts += 1
                assert payload['allowed_fields'] == {'/segments/1/speaker_id': 'n'}
                pov_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Người Kể Chính')
                ann_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Phát Thanh Viên')
                # First repair attempt wrongly tries to set speaker=addressee (POV); must be rejected!
                if repair_attempts == 1:
                    return {'patches': [{'path': '/segments/1/speaker_id', 'value': pov_code}]}
                return {'patches': [{'path': '/segments/1/speaker_id', 'value': ann_code}]}
            pov_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Người Kể Chính')
            total = len(payload['sentences'])
            return {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': 'Nghe loa.'},
                    {'first': 2, 'last': 2, 'type': 'dialogue', 'speaker_id': 'n',
                     'addressee_kind': 'character', 'addressee_id': pov_code, 'text_vi': 'Thông báo gọi tên.'},
                    {'first': 3, 'last': total, 'type': 'dialogue', 'speaker_id': pov_code, 'text_vi': 'Tôi hiểu rồi.'},
                ],
                'temp_entities': [],
            }

        endpoint = _ScriptEndpoint(respond)
        assert prepare_chapter(project, project.chapters()[0], endpoint)
        assert repair_attempts == 2
        spans = project.spans(1, 'vi')
        assert [s.speaker_id for s in spans] == [pov_char, announcer, pov_char]
        assert spans[1].addressee_id == internal_id(project, pov_char)


def test_unresolvable_dialogue_narrator_stops_within_bounded_retries_without_defaulting_gender(tmp_path: Path):
    text = 'Tôi nhìn quanh.\n“Người tiếp theo, bước vào!”'
    with Project(tmp_path / 'bounded', create=True) as project:
        _create_txt_project(project, text)
        with project.db:
            pov_char = register_character(project, 'Minh Anh', gender='female')
            project.db.execute('INSERT INTO chapter_povs VALUES (?,?,?)', (1, 'first_person', pov_char))

        def respond(kind, payload):
            if 'allowed_fields' in payload:
                # Model cannot identify the speaker and refuses to guess gender -> empty patches.
                return {'patches': []}
            return {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': 'Tôi nhìn quanh.'},
                    {'first': 2, 'last': 2, 'type': 'dialogue', 'speaker_id': 'n', 'text_vi': '“Bước vào!”'},
                ],
                'temp_entities': [],
            }

        endpoint = _ScriptEndpoint(respond)
        with pytest.raises(ScriptValidationError) as exc:
            prepare_chapter(project, project.chapters()[0], endpoint)
        assert exc.value.code == 'identity'
        assert len(endpoint.calls) == MAX_SCHEMA_ATTEMPTS
        assert project.spans(1) == []
        assert project.status(1, 'script', 'vi') == 'failed'
        with pytest.raises(ValueError):
            validate_chapter(project, 1)


def test_third_person_inner_thought_and_multi_pov_remain_distinct(tmp_path: Path):
    ch1 = 'Tôi tên Hải.\nHôm nay lạnh quá.\n“Đi thôi.”\nLinh nói: “Đợi đã.”'
    ch2 = 'Tôi là Khoa.\nPhải nhanh lên.\n“Tôi tới rồi.”'
    ch3 = 'Cơn mưa rơi ngoài sân.\nLinh nghĩ thầm về kế hoạch.\nKhoa nói: “Chúng ta xuất phát.”'
    with Project(tmp_path / 'multi-pov', create=True) as project:
        _create_txt_project(project, ch1, ch2, ch3)
        with project.db:
            hai = register_character(project, 'Hải', gender='male')
            linh = register_character(project, 'Linh', gender='female')
            khoa = register_character(project, 'Khoa', gender='male')
            project.db.executemany('INSERT INTO chapter_povs VALUES (?,?,?)', [
                (1, 'first_person', hai),
                (2, 'first_person', khoa),
                (3, 'third_person', None),
            ])

        def respond(kind, payload):
            codes = {r['canonical_name']: r['id'] for r in payload['registry']}
            total = len(payload['sentences'])
            if payload['chapter'] == 'Chương 1':
                rows = [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': '1'},
                    {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': 'n', 'text_vi': '2'},
                    {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': codes['Hải'], 'text_vi': '3'},
                    {'first': 4, 'last': total, 'type': 'dialogue', 'speaker_id': codes['Linh'], 'text_vi': '4'},
                ]
            elif payload['chapter'] == 'Chương 2':
                rows = [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': '1'},
                    {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': 'n', 'text_vi': '2'},
                    {'first': 3, 'last': total, 'type': 'dialogue', 'speaker_id': codes['Khoa'], 'text_vi': '3'},
                ]
            else:
                rows = [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': '1'},
                    {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': codes['Linh'], 'text_vi': '2'},
                    {'first': 3, 'last': total, 'type': 'dialogue', 'speaker_id': codes['Khoa'], 'text_vi': '3'},
                ]
            return {'segments': rows, 'temp_entities': []}

        endpoint = _ScriptEndpoint(respond)
        for chapter in project.chapters():
            assert prepare_chapter(project, chapter, endpoint)

        hai_role = f'character:{internal_id(project, hai)}'
        linh_role = f'character:{internal_id(project, linh)}'
        khoa_role = f'character:{internal_id(project, khoa)}'
        assert [voice_role_for_span(project, s) for s in project.spans(1)] == [hai_role, hai_role, hai_role, linh_role]
        assert [voice_role_for_span(project, s) for s in project.spans(2)] == [khoa_role, khoa_role, khoa_role]
        assert [voice_role_for_span(project, s) for s in project.spans(3)] == ['narrator', linh_role, khoa_role]
        assert set(workflow.voice_roles(project)) == {'narrator', hai_role, linh_role, khoa_role}


@pytest.mark.parametrize('chapter_text,name,self_ref,target_quote', [
    ('Tôi tên là Trần Minh Anh, hôm nay mới chuyển đến lớp này.', 'Trần Minh Anh', 'Tôi',
     'Tôi tên là Trần Minh Anh, hôm nay mới chuyển đến lớp này.'),
    ('My name is Mateo Silva, and I guard the harbor.', 'Mateo Silva', 'My',
     'My name is Mateo Silva, and I guard the harbor.'),
    ('俺は高橋蓮だ。', '高橋蓮', '俺', '俺は高橋蓮だ。'),
    ('“Tên tôi là Bùi Quốc Bảo,” tôi trả lời.', 'Bùi Quốc Bảo', 'tôi',
     '“Tên tôi là Bùi Quốc Bảo,” tôi trả lời.'),
])
def test_in_chapter_direct_self_identification_resolves_pov_across_languages_and_reopen(
    tmp_path: Path, chapter_text: str, name: str, self_ref: str, target_quote: str,
):
    root = tmp_path / 'self-id-book'
    with Project(root, create=True) as project:
        volume = _append_epub_volume(project, [chapter_text])

        def respond(payload):
            if 'chapters' in payload:
                return {
                    'new_or_updated_characters': [{
                        'id': 'char_protag',
                        'canonical_name': name,
                        'aliases': [],
                        'gender': 'unknown',
                        'traits': '',
                        'evidence': [{'chapter': 1, 'quote': chapter_text}],
                    }],
                    'chapter_povs': [{'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': None}],
                }
            assert payload['pov_repairs'] == [{'chapter': 1}]
            return {
                'patches': [{
                    'chapter': 1,
                    'pov_character_id': 'char_protag',
                    'evidence_kind': 'in_chapter_self_id',
                    'target_quote': target_quote,
                    'self_reference_quote': self_ref,
                    'name_quote': name,
                    'narrator_is_speaker': True,
                    'support': [],
                }]
            }

        chat = _PrescanEndpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert len(chat.calls) == 2
        resolved = resolve_id(project, name)
        assert resolved is not None
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': resolved}

    with Project(root) as reopened:
        no_send = _PrescanEndpoint(lambda _: pytest.fail('Cached prescan must not re-send'))
        assert prescan_volume(reopened, volume, no_send)
        assert chapter_pov(reopened, 1) == {'pov_type': 'first_person', 'pov_character_id': resolved}


@pytest.mark.parametrize('case,chapter_text,patch_override', [
    (
        'mention_without_self_ref',
        'Trần Minh Anh đứng bên cửa sổ.',
        {'target_quote': 'Trần Minh Anh đứng bên cửa sổ.', 'self_reference_quote': '',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
    (
        'different_sentences',
        'Tôi bước vào phòng. Trần Minh Anh đang đợi.',
        {'target_quote': 'Tôi bước vào phòng. Trần Minh Anh đang đợi.', 'self_reference_quote': 'Tôi',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
    (
        'other_speaker_flag_false',
        '“Tên em là Trần Minh Anh,” cô gái nói.',
        {'target_quote': '“Tên em là Trần Minh Anh,” cô gái nói.', 'self_reference_quote': 'em',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': False},
    ),
    (
        'other_speaker_dialogue_inside_quotes',
        '“Tên em là Trần Minh Anh,” cô gái nói.',
        {'target_quote': '“Tên em là Trần Minh Anh,” cô gái nói.', 'self_reference_quote': 'em',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
    (
        'bare_unattributed_dialogue',
        '“Tên tôi là Trần Minh Anh.”',
        {'target_quote': '“Tên tôi là Trần Minh Anh.”', 'self_reference_quote': 'tôi',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
    (
        'stripped_quotes_from_other_speaker_dialogue',
        'Lan nói: "Tên tôi là Trần Minh Anh."',
        {'target_quote': 'Tên tôi là Trần Minh Anh.', 'self_reference_quote': 'tôi',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
    (
        'other_character_name_as_self_ref',
        'Lan nhìn Trần Minh Anh.',
        {'target_quote': 'Lan nhìn Trần Minh Anh.', 'self_reference_quote': 'Lan',
         'name_quote': 'Trần Minh Anh', 'narrator_is_speaker': True},
    ),
])
def test_in_chapter_pov_rejects_name_mentions_and_other_speakers_dialogue(
    tmp_path: Path, case: str, chapter_text: str, patch_override: dict[str, Any],
):
    with Project(tmp_path / f'reject-{case}', create=True) as project:
        volume = _append_epub_volume(project, [chapter_text])
        attempts = 0

        def respond(payload):
            nonlocal attempts
            if 'chapters' in payload:
                chars = [{
                    'id': 'char_target',
                    'canonical_name': 'Trần Minh Anh',
                    'aliases': [],
                    'gender': 'unknown',
                    'traits': '',
                    'evidence': [{'chapter': 1, 'quote': chapter_text}],
                }]
                if 'Lan' in chapter_text:
                    chars.append({
                        'id': 'char_lan',
                        'canonical_name': 'Lan',
                        'aliases': [],
                        'gender': 'female',
                        'traits': '',
                        'evidence': [{'chapter': 1, 'quote': chapter_text}],
                    })
                return {
                    'new_or_updated_characters': chars,
                    'chapter_povs': [{'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': None}],
                }
            attempts += 1
            if attempts == 1:
                return {
                    'patches': [{
                        'chapter': 1,
                        'pov_character_id': 'char_target',
                        'evidence_kind': 'in_chapter_self_id',
                        'support': [],
                        **patch_override,
                    }]
                }
            # Fallback to honest unresolved null when evidence is insufficient.
            return {
                'patches': [{'chapter': 1, 'pov_character_id': None, 'target_quote': '', 'support': []}]
            }

        chat = _PrescanEndpoint(respond)
        assert prescan_volume(project, volume, chat)
        assert attempts == 2
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}


def test_saved_project_audit_blocks_wrong_audio_preserves_paid_text_and_fixes_surgically_across_reopen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    ch1 = 'Tôi bước vào lớp.\n“Đừng động đậy!”\n“Tôi hiểu rồi,” tôi nói.'
    ch2 = 'Tôi quay về nhà.\n“Chào buổi tối,” tôi nói.'
    tts = _make_tts(tmp_path)
    spoken: list[tuple[str, str]] = []

    class FakeSession:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def voices(self, language):
            return [
                local_tts.Voice('narrator_v', 'Người kể ngoài', language),
                local_tts.Voice('protag_v', 'Nhân vật chính', language),
                local_tts.Voice('guard_v', 'Bảo vệ', language),
            ]

        def synthesize_batch(self, clips):
            for value, voice, _language, output in clips:
                spoken.append((value.strip(), voice))
                output.write_bytes(b'WAV')

    def fake_encode(clips, output: Path, *, pauses_ms=None):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'NEW-MP3')

    monkeypatch.setattr(backend, 'TtsSession', FakeSession)
    monkeypatch.setattr(backend, 'encode_chapter', fake_encode)

    root = tmp_path / 'saved-legacy-book'
    with Project(root, create=True) as project:
        _create_txt_project(project, ch1, ch2)
        with project.db:
            protag = register_character(project, 'Nguyễn Duy', gender='male')
            guard = register_character(project, 'Bảo Vệ', gender='male')
            protag_int = internal_id(project, protag)
            guard_int = internal_id(project, guard)
            assert protag_int is not None and guard_int is not None

            # Seed Chapter 1 with 1 broken dialogue span carrying SYS_NARRATOR (simulating older saved bug).
            cut1 = ch1.index('\n') + 1
            cut2 = ch1.index('\n', cut1) + 1
            project.apply_analysis(1, 0, len(ch1), [
                AnalysisSpan(0, cut1, 'narrator', protag),
                AnalysisSpan(cut1, cut2, 'narrator', 'SYS_NARRATOR'),
                AnalysisSpan(cut2, len(ch1), 'character', protag),
            ], [], {})
            spans1 = project.spans(1)
            project.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id=?, pov_type='first_person', pov_character_id=? WHERE id=?",
                (protag, protag, spans1[0].id),
            )
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id='SYS_NARRATOR', role='narrator', character=NULL, "
                "pov_type='first_person', pov_character_id=? WHERE id=?",
                (protag, spans1[1].id),
            )
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=?, pov_type='first_person', pov_character_id=? WHERE id=?",
                (protag, protag, spans1[2].id),
            )
            project.save_generated(1, 'vi', {
                spans1[0].id: 'Tôi bước vào lớp.',
                spans1[1].id: '“Đừng động đậy!” (bản dịch trả phí)',
                spans1[2].id: '“Tôi hiểu rồi,” tôi nói.',
            })
            # Also store a done receipt containing that broken dialogue segment.
            bad_receipt = {
                'pov_type': 'first_person',
                'pov_character_id': protag,
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': protag, 'emotion': 'neutral',
                     'pov_type': 'first_person', 'pov_character_id': protag,
                     'addressee_kind': 'unknown', 'addressee_id': None, 'text_vi': 'Tôi bước vào lớp.'},
                    {'first': 2, 'last': 2, 'type': 'dialogue', 'speaker_id': 'SYS_NARRATOR', 'emotion': 'neutral',
                     'pov_type': 'first_person', 'pov_character_id': protag,
                     'addressee_kind': 'character', 'addressee_id': protag,
                     'text_vi': '“Đừng động đậy!” (bản dịch trả phí)'},
                    {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': protag, 'emotion': 'neutral',
                     'pov_type': 'first_person', 'pov_character_id': protag,
                     'addressee_kind': 'unknown', 'addressee_id': None, 'text_vi': '“Tôi hiểu rồi,” tôi nói.'},
                ],
                'temp_entities': [], 'facts': [], 'aliases': [], 'pauses': [],
            }
            project.db.execute(
                "INSERT INTO script_chunks VALUES (1,'vi',0,?,'fp1','done',?)",
                (len(ch1), json.dumps(bad_receipt, ensure_ascii=False)),
            )
            project.db.execute("INSERT INTO script_chunks VALUES (1,'vi',-1,?,'fp1r','done','{\"mappings\":[]}')", (len(ch1),))
            project.db.execute("INSERT INTO work VALUES (1,'script','vi',0,'fp1','done')")
            project.db.execute("INSERT INTO work VALUES (1,'reconcile','vi',0,'fp1r','done')")

            # Seed Chapter 2 completely valid.
            c2_cut = ch2.index('\n') + 1
            project.apply_analysis(2, 0, len(ch2), [
                AnalysisSpan(0, c2_cut, 'narrator', protag),
                AnalysisSpan(c2_cut, len(ch2), 'character', protag),
            ], [], {})
            spans2 = project.spans(2)
            project.db.execute(
                "UPDATE spans SET segment_type='narration', speaker_id=?, pov_type='first_person', pov_character_id=? WHERE id=?",
                (protag, protag, spans2[0].id),
            )
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', speaker_id=?, pov_type='first_person', pov_character_id=? WHERE id=?",
                (protag, protag, spans2[1].id),
            )
            project.save_generated(2, 'vi', {
                spans2[0].id: 'Tôi quay về nhà.',
                spans2[1].id: '“Chào buổi tối,” tôi nói.',
            })
            project.db.executemany(
                "INSERT INTO chapter_runs VALUES (?,?,?,'done')",
                [(1, 'analyze', ''), (1, 'scene', ''), (1, 'translate', 'vi'),
                 (2, 'analyze', ''), (2, 'scene', ''), (2, 'translate', 'vi')],
            )
            project.db.executemany("INSERT INTO audio VALUES (?,'vi','old-fp',1)", [(1,), (2,)])

        identity = local_tts.model_identity(tts)
        project.set_voice('vi', 'narrator', identity, 'narrator_v', True)
        project.set_voice('vi', f'character:{protag_int}', identity, 'protag_v', True)
        project.set_voice('vi', f'character:{guard_int}', identity, 'guard_v', True)
        for cid in (1, 2):
            mp3 = project.audio_path(cid, 'vi')
            mp3.parent.mkdir(parents=True, exist_ok=True)
            mp3.write_bytes(f'ORIGINAL-MP3-{cid}'.encode('ascii'))
            with project.db:
                project.db.execute("UPDATE audio SET current=1 WHERE chapter=? AND version='vi'", (cid,))

        # Audit detects ONLY Chapter 1's bad dialogue span, invalidates ONLY Ch1 audio, preserves MP3 files & paid text.
        issues = audit_saved_scripts(project)
        assert len(issues) == 1 and issues[0]['chapter_id'] == 1
        assert issues[0]['flagged_spans'] == [spans1[1].id]
        assert not project.audio_current(1, 'vi')
        assert project.audio_current(2, 'vi')
        assert project.audio_path(1, 'vi').read_bytes() == b'ORIGINAL-MP3-1'
        assert project.audio_path(2, 'vi').read_bytes() == b'ORIGINAL-MP3-2'

        rechecked_spans = project.spans(1, 'vi')
        assert rechecked_spans[1].role == 'review'
        assert rechecked_spans[1].translation == '“Đừng động đậy!” (bản dịch trả phí)'
        assert 'narrator' not in workflow.voice_roles(project)
        with pytest.raises(DialogueNarratorSpeakerError):
            voice_role_for_span(project, rechecked_spans[1])
        with pytest.raises(DialogueNarratorSpeakerError):
            validate_chapter(project, 1, 'vi')
        with pytest.raises(DialogueNarratorSpeakerError):
            Runner(project).run('audio', 'vi', 1, tts=tts)
        assert not spoken  # No wrong audio synthesized!

        # Preview sample must never include the broken dialogue-as-narrator span.
        sample = find_dialogue_sample(project, 'vi', 'omnivoice')
        assert sample is None or all(turn.span_id != spans1[1].id for turn in sample.turns)

        # prepare_chapter must NOT re-send paid chapters to AI!
        never_call = _ScriptEndpoint(lambda *_: pytest.fail('Must not re-send saved chapter'))
        with pytest.raises(DialogueNarratorSpeakerError):
            prepare_chapter(project, project.chapters()[0], never_call)
        assert not never_call.calls

    # Reopen is idempotent; then user fixes ONLY the one broken span manually (zero AI calls!).
    with Project(root) as reopened:
        again = audit_saved_scripts(reopened)
        assert len(again) == 1 and again[0]['chapter_id'] == 1
        assert not reopened.audio_current(1, 'vi')
        assert reopened.audio_current(2, 'vi')

        bad_span = reopened.spans(1, 'vi')[1]
        guard_int = internal_id(reopened, guard)
        assert guard_int is not None
        reopened.set_speaker(bad_span.id, 'character', guard_int)
        reopened.confirm_translation(bad_span.id, 'vi')
        assert audit_saved_scripts(reopened) == []
        validate_chapter(reopened, 1, 'vi')
        assert reopened.spans(1, 'vi')[1].translation == '“Đừng động đậy!” (bản dịch trả phí)'

        Runner(reopened).run('audio', 'vi', 1, tts=tts)
        assert reopened.audio_current(1, 'vi')
        assert reopened.audio_path(2, 'vi').read_bytes() == b'ORIGINAL-MP3-2'
        assert ('Tôi bước vào lớp.', 'protag_v') in spoken
        assert ('“Đừng động đậy!”', 'guard_v') in spoken
        assert ('(bản dịch trả phí)', 'guard_v') in spoken
        assert ('“Tôi hiểu rồi,” tôi nói.', 'protag_v') in spoken
        assert all(v != 'narrator_v' for _, v in spoken)


def test_unpersisted_paid_combined_receipt_repairs_dialogue_narrator_without_retranslating(tmp_path: Path):
    text = 'Tôi mở cửa thấy Khách Lạ.\n“Ai đấy?”'
    with Project(tmp_path / 'receipt-repair', create=True) as project:
        _create_txt_project(project, text)
        with project.db:
            protag = register_character(project, 'Hải Đăng', gender='male')
            guest = register_character(project, 'Khách Lạ', gender='female')
            project.db.execute('INSERT INTO chapter_povs VALUES (?,?,?)', (1, 'first_person', protag))

        # Run once with valid output to get the exact matching fingerprint, then corrupt the stored receipt
        # and clear spans to simulate resuming an unpersisted paid combined receipt with dialogue+SYS_NARRATOR.
        def initial(kind, payload):
            guest_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Khách Lạ')
            return {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': 'Tôi mở cửa.'},
                    {'first': 2, 'last': 2, 'type': 'dialogue', 'speaker_id': guest_code, 'text_vi': '“Ai đấy?” (trả phí)'},
                ],
                'temp_entities': [],
            }

        assert prepare_chapter(project, project.chapters()[0], _ScriptEndpoint(initial))
        row = project.db.execute("SELECT result, fingerprint FROM script_chunks WHERE chapter=1 AND unit=0").fetchone()
        receipt = json.loads(row[0])
        receipt['segments'][1]['speaker_id'] = 'SYS_NARRATOR'
        with project.db:
            project.db.execute('DELETE FROM spans WHERE chapter=1')
            project.db.execute(
                "UPDATE script_chunks SET result=? WHERE chapter=1 AND unit=0",
                (json.dumps(receipt, ensure_ascii=False),),
            )
            project.db.execute("DELETE FROM script_chunks WHERE chapter=1 AND unit=-2")
            project.db.execute("UPDATE chapter_runs SET state='pending' WHERE chapter=1")

        def repair_only(kind, payload):
            assert kind == 'script' and 'allowed_fields' in payload
            assert payload['allowed_fields'] == {'/segments/1/speaker_id': 'SYS_NARRATOR'}
            assert 'trả phí' not in json.dumps(payload, ensure_ascii=False)
            guest_code = next(r['id'] for r in payload['registry'] if r['canonical_name'] == 'Khách Lạ')
            return {'patches': [{'path': '/segments/1/speaker_id', 'value': guest_code}]}

        repair_ep = _ScriptEndpoint(repair_only, translate=lambda _: pytest.fail('Must not re-translate paid text'))
        assert prepare_chapter(project, project.chapters()[0], repair_ep)
        assert [k for k, _, _ in repair_ep.calls] == ['script']
        spans = project.spans(1, 'vi')
        assert [s.speaker_id for s in spans] == [protag, guest]
        assert spans[1].translation == '“Ai đấy?” (trả phí)'


def test_confirm_pov_narrator_by_scene_and_chapter_preserves_dialogue_manual_edits_and_locked_voices(
    tmp_path: Path,
):
    ch1 = 'Tôi tỉnh dậy.\nTrời vẫn tối.\n“Dậy đi,” Lan gọi.\nTôi đứng lên.\nTôi bước ra cửa.'
    ch2 = 'Tôi nhớ lại.\n“Đi thôi,” Lan nói.'
    root = tmp_path / 'pov-confirm'
    with Project(root, create=True) as project:
        volume = _append_epub_volume(project, [ch1, ch2])
        with project.db:
            minh = register_character(project, 'Minh', gender='male')
            lan = register_character(project, 'Lan', gender='female')
            minh_int = internal_id(project, minh)
            lan_int = internal_id(project, lan)
            assert minh_int is not None and lan_int is not None

        # Simulate completed prescan with unresolved first_person on both chapters.
        assert prescan_volume(project, volume, _PrescanEndpoint(lambda payload: (
            {
                'new_or_updated_characters': [],
                'chapter_povs': [
                    {'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': None},
                    {'chapter': 2, 'pov_type': 'first_person', 'pov_character_id': None},
                ],
            }
            if 'chapters' in payload
            else {
                'patches': [
                    {'chapter': row['chapter'], 'pov_character_id': None, 'target_quote': '', 'support': []}
                    for row in payload['pov_repairs']
                ]
            }
        )))

        # Seed spans for Ch1 and Ch2.
        lines1 = ch1.splitlines(keepends=True)
        pos = 0
        spans_spec1: list[AnalysisSpan] = []
        for idx, line in enumerate(lines1):
            role = 'character' if idx == 2 else 'narrator'
            spk = lan if idx == 2 else 'SYS_NARRATOR'
            spans_spec1.append(AnalysisSpan(pos, pos + len(line), role, spk))
            pos += len(line)
        lines2 = ch2.splitlines(keepends=True)
        with project.db:
            project.apply_analysis(1, 0, len(ch1), spans_spec1, [], {})
            s1 = project.spans(1)
            for idx, sp in enumerate(s1):
                seg_type = 'dialogue' if idx == 2 else ('inner_thought' if idx == 1 else 'narration')
                project.db.execute(
                    "UPDATE spans SET segment_type=?, pov_type='first_person', pov_character_id=NULL WHERE id=?",
                    (seg_type, sp.id),
                )
            project.save_generated(1, 'vi', {sp.id: f'Dịch {i}' for i, sp in enumerate(s1)})
            # Make span 1 manually edited to Lan's thought so we verify manual protection!
            project.set_speaker(s1[1].id, 'character', lan_int)
            project.set_translation(s1[0].id, 'vi', 'Bản dịch tay giữ nguyên')

            project.apply_analysis(2, 0, len(ch2), [
                AnalysisSpan(0, len(lines2[0]), 'narrator', 'SYS_NARRATOR'),
                AnalysisSpan(len(lines2[0]), len(ch2), 'character', lan),
            ], [], {})
            s2 = project.spans(2)
            project.db.execute(
                "UPDATE spans SET segment_type='narration', pov_type='first_person', pov_character_id=NULL WHERE id=?",
                (s2[0].id,),
            )
            project.db.execute(
                "UPDATE spans SET segment_type='dialogue', pov_type='first_person', pov_character_id=NULL WHERE id=?",
                (s2[1].id,),
            )
            project.save_generated(2, 'vi', {s2[0].id: 'Ch2 dịch 0', s2[1].id: 'Ch2 dịch 1'})
            project.db.executemany("INSERT INTO audio VALUES (?,'vi','fp',1)", [(1,), (2,)])

        project.set_voice('vi', f'character:{minh_int}', 'kokoro:fixture', 'minh-locked', True)
        project.set_voice('vi', f'character:{lan_int}', 'kokoro:fixture', 'lan-locked', True)
        with project.db:
            project.db.execute("UPDATE audio SET current=1 WHERE version='vi'")

        # 1. Confirm ONLY scene 1 (spans 0..2) in Chapter 1 -> span 0 updated, manual span 1 preserved,
        # dialogue span 2 preserved, scene 2 (spans 3..4) untouched, Chapter 2 untouched!
        updated_scene = project.confirm_pov_narrator(
            1, minh_int, scope='scene', start_offset=s1[0].start, end_offset=s1[2].end,
        )
        assert updated_scene == 1
        after_scene = project.spans(1, 'vi')
        assert after_scene[0].pov_character_id == minh and after_scene[0].translation == 'Bản dịch tay giữ nguyên'
        assert after_scene[1].manual and after_scene[1].speaker_id == lan  # manual edit preserved!
        assert after_scene[2].segment_type == 'dialogue' and after_scene[2].speaker_id == lan  # dialogue preserved!
        assert after_scene[3].pov_character_id is None and after_scene[4].pov_character_id is None  # scene 2 untouched!
        assert project.spans(2)[0].pov_character_id is None  # Ch2 untouched!
        assert project.db.execute("SELECT current FROM audio WHERE chapter=1 AND version='vi'").fetchone() == (0,)
        assert project.db.execute("SELECT current FROM audio WHERE chapter=2 AND version='vi'").fetchone() == (1,)

        # 2. Confirm Chapter 2 once (chapter scope) -> updates Ch2 narration + chapter_povs + prescan cache.
        updated_ch2 = project.confirm_pov_narrator(2, minh_int, scope='chapter')
        assert updated_ch2 == 1
        assert chapter_pov(project, 2) == {'pov_type': 'first_person', 'pov_character_id': minh}
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': None}
        assert project.spans(2)[0].pov_character_id == minh
        assert project.spans(2)[1].speaker_id == lan  # dialogue untouched!
        assert project.voice_assignments('vi', 'kokoro')[f'character:{minh_int}'] == ('kokoro:fixture', 'minh-locked', True)
        assert project.voice_assignments('vi', 'kokoro')[f'character:{lan_int}'] == ('kokoro:fixture', 'lan-locked', True)

    # Reopen + reuse prescan cache must preserve manual chapter POV confirmation without calling AI.
    with Project(root) as reopened:
        assert prescan_volume(reopened, volume, _PrescanEndpoint(lambda _: pytest.fail('Must reuse cache')))
        assert chapter_pov(reopened, 2) == {'pov_type': 'first_person', 'pov_character_id': minh}
        assert reopened.spans(2)[0].pov_character_id == minh


def test_repair_fields_exposes_dialogue_narrator_but_keeps_narration_and_known_speakers_immutable():
    candidate = {
        'pov_type': 'first_person',
        'pov_character_id': 'c1',
        'segments': [
            {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n', 'text_vi': 'Giữ 1.'},
            {'first': 2, 'last': 2, 'type': 'inner_thought', 'speaker_id': 'n', 'text_vi': 'Giữ 2.'},
            {'first': 3, 'last': 3, 'type': 'dialogue', 'speaker_id': 'n', 'text_vi': 'Giữ 3.',
             'addressee_kind': 'character', 'addressee_id': 'c1'},
            {'first': 4, 'last': 4, 'type': 'dialogue', 'speaker_id': 'c2', 'text_vi': 'Giữ 4.'},
        ],
        'temp_entities': [],
        'facts': [],
        'aliases': [],
        'pauses': [],
    }
    payload = {
        'registry': [{'id': 'c1', 'canonical_name': 'An'}, {'id': 'c2', 'canonical_name': 'Bình'}],
        'system_roles': {'n': 'Narrator', 'g': 'Crowd', 'm': 'Male', 'f': 'Female'},
        'sentences': [{'id': i, 'text': f'Sentence {i}.'} for i in range(1, 5)],
    }
    fields = repair_fields(candidate, script_schema(_SCRIPT_SCHEMA, fixed_pov=True), payload)
    assert fields == {'/segments/2/speaker_id': 'n'}
    rep = repair_payload(candidate, fields, payload, ValueError('identity'))
    assert 'speaker_rules' in rep
    assert [s['id'] for s in rep['sentences']] == [2, 3, 4]
    assert 'Giữ 3.' not in json.dumps(rep, ensure_ascii=False)
    # Rejects patching speaker_id to addressee_id ('c1') or back to 'n'
    for bad_target in ('n', 'SYS_NARRATOR', 'c1'):
        with pytest.raises(ScriptValidationError) as exc:
            apply_patches(candidate, {'patches': [{'path': '/segments/2/speaker_id', 'value': bad_target}]}, fields)
        assert exc.value.code == 'identity'
    repaired = apply_patches(candidate, {'patches': [{'path': '/segments/2/speaker_id', 'value': 'c2'}]}, fields)
    assert repaired['segments'][2]['speaker_id'] == 'c2'
    assert repaired['segments'][2]['text_vi'] == 'Giữ 3.'


def test_name_mention_not_speaker_and_quick_workflow_blocks_until_fixed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    text = (
        'Tôi nhìn thấy Phạm Gia Huy đứng ngoài hành lang.\n'
        'Đỗ Khánh Linh nói: “Cậu ta đến muộn rồi.”\n'
        '“Tôi biết,” tôi đáp.'
    )
    tts = _make_tts(tmp_path)
    spoken: list[tuple[str, str]] = []

    class FakeSession:
        def __init__(self, config):
            self.config = config

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def voices(self, language):
            return [
                local_tts.Voice('narr_v', 'Narrator', language),
                local_tts.Voice('pov_v', 'POV', language),
                local_tts.Voice('huy_v', 'Huy', language),
                local_tts.Voice('linh_v', 'Linh', language),
            ]

        def synthesize_batch(self, clips):
            for value, voice, _language, output in clips:
                spoken.append((value.strip(), voice))
                output.write_bytes(b'WAV')

    def fake_encode(clips, output: Path, *, pauses_ms=None):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b'ID3-MP3')

    monkeypatch.setattr(backend, 'TtsSession', FakeSession)
    monkeypatch.setattr(workflow, 'TtsSession', FakeSession)
    monkeypatch.setattr(backend, 'encode_chapter', fake_encode)
    monkeypatch.setattr(
        workflow, 'merge_chapters',
        lambda chapters, output: output.write_bytes(b''.join(p.read_bytes() for p in chapters)),
    )

    with Project(tmp_path / 'quick-mention', create=True) as project:
        _create_txt_project(project, text)
        with project.db:
            pov = register_character(project, 'Người Kể', gender='male')
            huy = register_character(project, 'Phạm Gia Huy', gender='male')
            linh = register_character(project, 'Đỗ Khánh Linh', gender='female')
            pov_int = internal_id(project, pov)
            huy_int = internal_id(project, huy)
            linh_int = internal_id(project, linh)
            assert pov_int is not None and huy_int is not None and linh_int is not None
            project.db.execute('INSERT INTO chapter_povs VALUES (?,?,?)', (1, 'first_person', pov))

        def respond(kind, payload):
            codes = {r['canonical_name']: r['id'] for r in payload['registry']}
            total = len(payload['sentences'])
            return {
                'segments': [
                    {'first': 1, 'last': 1, 'type': 'narration', 'speaker_id': 'n',
                     'text_vi': 'Tôi nhìn thấy Phạm Gia Huy đứng ngoài hành lang.'},
                    {'first': 2, 'last': total - 1, 'type': 'dialogue', 'speaker_id': codes['Đỗ Khánh Linh'],
                     'addressee_kind': 'character', 'addressee_id': codes['Người Kể'],
                     'text_vi': 'Đỗ Khánh Linh nói: “Cậu ta đến muộn rồi.”'},
                    {'first': total, 'last': total, 'type': 'dialogue', 'speaker_id': codes['Người Kể'],
                     'addressee_kind': 'character', 'addressee_id': codes['Đỗ Khánh Linh'],
                     'text_vi': '“Tôi biết.”'},
                ],
                'temp_entities': [],
            }

        assert prepare_chapter(project, project.chapters()[0], _ScriptEndpoint(respond))
        spans = project.spans(1, 'vi')
        # Huy was mentioned in narration and referred to in dialogue, never assigned as speaker or POV.
        assert [s.speaker_id for s in spans] == [pov, linh, pov]
        assert f'character:{huy_int}' not in workflow.voice_roles(project)

        identity = local_tts.model_identity(tts)
        project.set_voice('vi', f'character:{pov_int}', identity, 'pov_v', True)
        project.set_voice('vi', f'character:{linh_int}', identity, 'linh_v', True)
        with project.db:
            project.db.executemany(
                "INSERT OR REPLACE INTO chapter_runs VALUES (1,'phase',?,'approved')",
                [('1',), ('2',)],
            )
            # Corrupt span 2 to dialogue+SYS_NARRATOR as if loaded from a buggy older Quick run.
            project.db.execute(
                "UPDATE spans SET speaker_id='SYS_NARRATOR', role='narrator', character=NULL WHERE id=?",
                (spans[2].id,),
            )

        # Phase 1 analyze_book and Phase 4 synthesize_chapters must block cleanly without AI replay or wrong MP3.
        with pytest.raises(DialogueNarratorSpeakerError):
            workflow.analyze_book(
                project,
                _ScriptEndpoint(lambda *_: pytest.fail('Must not re-send paid chapter')),
                lambda _: None,
                lambda: False,
            )
        with pytest.raises(DialogueNarratorSpeakerError):
            workflow.synthesize_chapters(project, tts, lambda _: None, lambda: False)
        assert not spoken

        # After fixing the single span, synthesis + merge succeed with consistent base voices.
        project.set_speaker(spans[2].id, 'character', pov_int, preserve_translation=True)
        workflow.synthesize_chapters(project, tts, lambda _: None, lambda: False)
        workflow.merge_export(project, lambda _: None, lambda: False)
        assert spoken
        assert all(voice != 'narr_v' for _, voice in spoken)
        assert any(voice == 'pov_v' for _, voice in spoken)
        assert any(voice == 'linh_v' for _, voice in spoken)


def test_manual_pov_per_span_survives_reanalysis_and_supports_revision_and_chapter_scope(tmp_path: Path):
    lines1 = [
        'Cảnh một: Tôi bước vào phòng.\n',
        'Cảnh một: Mình phải giữ bình tĩnh.\n',
        '“Cậu ổn không?”\n',
        'Cảnh hai: Tôi đứng bên cửa sổ.\n',
        'Cảnh hai: Gió thổi rất mạnh.\n',
        'Tôi khẽ thở dài.',
    ]
    ch1 = ''.join(lines1)
    ch2 = 'Tôi nhớ chuyện hôm qua.\n“Đi thôi,” Lan nói.'
    root = tmp_path / 'pov-reanalysis'
    with Project(root, create=True) as project:
        volume = _append_epub_volume(project, [ch1, ch2])
        with project.db:
            minh = register_character(project, 'Minh', gender='male')
            lan = register_character(project, 'Lan', gender='female')
            minh_int = internal_id(project, minh)
            lan_int = internal_id(project, lan)
            assert minh_int is not None and lan_int is not None

        assert prescan_volume(project, volume, _PrescanEndpoint(lambda payload: (
            {
                'new_or_updated_characters': [],
                'chapter_povs': [
                    {'chapter': 1, 'pov_type': 'first_person', 'pov_character_id': None},
                    {'chapter': 2, 'pov_type': 'first_person', 'pov_character_id': None},
                ],
            }
            if 'chapters' in payload
            else {
                'patches': [
                    {'chapter': row['chapter'], 'pov_character_id': None, 'target_quote': '', 'support': []}
                    for row in payload['pov_repairs']
                ]
            }
        )))

        # Initial chapter preparation produces unresolved first-person POV across both scenes.
        def unresolved_script(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
            assert kind == 'script'
            codes = {r['canonical_name']: r['id'] for r in payload['registry']}
            sents = payload['sentences']
            rows: list[dict[str, Any]] = []
            for sent in sents:
                txt = sent['text']
                if 'Cậu ổn không' in txt:
                    rows.append({
                        'first': sent['id'], 'last': sent['id'], 'type': 'dialogue',
                        'speaker_id': codes['Lan'], 'text_vi': txt.strip(),
                    })
                elif 'bình tĩnh' in txt:
                    rows.append({
                        'first': sent['id'], 'last': sent['id'], 'type': 'inner_thought',
                        'speaker_id': 'n', 'text_vi': txt.strip(),
                    })
                else:
                    rows.append({
                        'first': sent['id'], 'last': sent['id'], 'type': 'narration',
                        'speaker_id': 'n', 'text_vi': txt.strip(),
                    })
            return {'segments': rows, 'temp_entities': []}

        chapter1 = project.chapters()[0]
        assert prepare_chapter(project, chapter1, _ScriptEndpoint(unresolved_script))
        initial = project.spans(1, 'vi')
        assert len(initial) == 6
        assert all(initial[i].pov_type == 'first_person' and initial[i].pov_character_id is None for i in (0, 1, 3, 4, 5))

        # Add manual translation on span 0, manual speaker edit on span 5, and locked voices.
        project.set_translation(initial[0].id, 'vi', 'Bản dịch tay cảnh 1')
        project.set_speaker(initial[5].id, 'character', lan_int)
        project.set_voice('vi', f'character:{minh_int}', 'kokoro:fixture', 'minh-locked', True)
        project.set_voice('vi', f'character:{lan_int}', 'kokoro:fixture', 'lan-locked', True)

        # Confirm exact spans: Scene 1 (spans 0, 1) -> Minh; Scene 2 span 3 -> Lan; leave span 4 unresolved.
        assert project.confirm_pov_narrator(1, minh_int, scope='scene', span_ids=[initial[0].id, initial[1].id]) == 2
        assert project.confirm_pov_narrator(1, lan_int, scope='scene', span_ids=[initial[3].id]) == 1

        protected = protected_ranges(project, 1)
        assert (initial[0].start, initial[0].end) in protected
        assert (initial[1].start, initial[1].end) in protected
        assert (initial[3].start, initial[3].end) in protected
        assert (initial[5].start, initial[5].end) in protected
        assert (initial[2].start, initial[2].end) not in protected
        assert (initial[4].start, initial[4].end) not in protected

        # Re-analyze chapter with force=True -> model returns unresolved POV again, but manual per-span POV survives!
        assert prepare_chapter(project, chapter1, _ScriptEndpoint(unresolved_script), force=True)
        after_reanalysis = project.spans(1, 'vi')
        assert len(after_reanalysis) == 6
        assert after_reanalysis[0].pov_character_id == minh and after_reanalysis[0].pov_manual is True
        assert after_reanalysis[0].translation == 'Bản dịch tay cảnh 1'
        assert after_reanalysis[1].pov_character_id == minh and after_reanalysis[1].pov_manual is True
        assert after_reanalysis[1].segment_type == 'inner_thought' and after_reanalysis[1].speaker_id == minh
        assert after_reanalysis[2].segment_type == 'dialogue' and after_reanalysis[2].speaker_id == lan
        assert after_reanalysis[3].pov_character_id == lan and after_reanalysis[3].pov_manual is True
        assert after_reanalysis[4].pov_type == 'first_person' and after_reanalysis[4].pov_character_id is None
        assert after_reanalysis[4].pov_manual is False
        assert after_reanalysis[5].manual is True and after_reanalysis[5].speaker_id == lan
        assert project.voice_assignments('vi', 'kokoro')[f'character:{minh_int}'] == ('kokoro:fixture', 'minh-locked', True)
        assert project.voice_assignments('vi', 'kokoro')[f'character:{lan_int}'] == ('kokoro:fixture', 'lan-locked', True)

        # Revise earlier confirmed POV decisions (span 1 -> Lan, span 3 -> third_person) and re-analyze again!
        assert project.confirm_pov_narrator(1, lan_int, scope='scene', span_ids=[after_reanalysis[1].id]) == 1
        assert project.confirm_pov_narrator(1, None, scope='scene', span_ids=[after_reanalysis[3].id]) == 1
        assert prepare_chapter(project, chapter1, _ScriptEndpoint(unresolved_script), force=True)
        after_revision = project.spans(1, 'vi')
        assert after_revision[0].pov_character_id == minh and after_revision[0].pov_manual is True
        assert after_revision[1].pov_character_id == lan and after_revision[1].pov_manual is True
        assert (after_revision[3].pov_type, after_revision[3].pov_character_id, after_revision[3].speaker_id, after_revision[3].pov_manual) == (
            'third_person', None, 'SYS_NARRATOR', True,
        )
        assert after_revision[5].manual is True and after_revision[5].speaker_id == lan

        # Whole-chapter assignment still works, updates chapter_povs, and allows a subsequent per-span override that survives re-analysis.
        updated_chapter = project.confirm_pov_narrator(1, minh_int, scope='chapter')
        assert updated_chapter == 3  # spans 1, 3, 4 changed to Minh; span 0 already Minh; span 2 dialogue; span 5 manual
        assert chapter_pov(project, 1) == {'pov_type': 'first_person', 'pov_character_id': minh}
        assert chapter_pov(project, 2) == {'pov_type': 'first_person', 'pov_character_id': None}
        after_chapter = project.spans(1, 'vi')
        assert all(after_chapter[i].pov_character_id == minh and not after_chapter[i].pov_manual for i in (0, 1, 3, 4))
        assert after_chapter[2].segment_type == 'dialogue' and after_chapter[2].speaker_id == lan
        assert after_chapter[5].manual is True and after_chapter[5].speaker_id == lan

        # Override ONLY span 3 to Lan on top of chapter-level Minh -> re-analysis preserves chapter Minh + span 3 Lan!
        assert project.confirm_pov_narrator(1, lan_int, scope='scene', span_ids=[after_chapter[3].id]) == 1
        assert prepare_chapter(project, chapter1, _ScriptEndpoint(unresolved_script), force=True)
        final_spans = project.spans(1, 'vi')
        assert final_spans[0].pov_character_id == minh and final_spans[0].translation == 'Bản dịch tay cảnh 1'
        assert final_spans[1].pov_character_id == minh and final_spans[4].pov_character_id == minh
        assert final_spans[3].pov_character_id == lan and final_spans[3].pov_manual is True
        assert final_spans[2].segment_type == 'dialogue' and final_spans[2].speaker_id == lan
        assert final_spans[5].manual is True and final_spans[5].speaker_id == lan
        assert project.voice_assignments('vi', 'kokoro')[f'character:{minh_int}'] == ('kokoro:fixture', 'minh-locked', True)
        assert project.voice_assignments('vi', 'kokoro')[f'character:{lan_int}'] == ('kokoro:fixture', 'lan-locked', True)


