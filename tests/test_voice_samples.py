from __future__ import annotations

import sys

from pathlib import Path

import pytest

from story_audiobook.backend import Runner, UncertainError
from story_audiobook.chat_client import ChatConfig, ChatError, ChatSchemaError
from story_audiobook.importers import DraftChapter
from story_audiobook.local_tts import Voice
from story_audiobook.store import AnalysisSpan, Project
from story_audiobook.voice_selection import (
    design_omni_voices,
    has_uncertain_voice,
    propose_voices,
    representative_dialogue,
    voice_work_state,
)
from story_audiobook.workflow import voice_roles

_CATALOG = [
    Voice('vi_an', 'An (Nữ miền Bắc)', 'vi-VN'),
    Voice('vi_binh', 'Bình (Nam miền Bắc)', 'vi-VN'),
    Voice('vi_chi', 'Chi (Nữ miền Nam)', 'vi-VN'),
    Voice('vi_duc', 'Đức (Nam miền Nam)', 'vi-VN'),
]


class _FakeEndpoint:
    def __init__(self, handler) -> None:
        self.config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture-voice')
        self.calls = 0
        self.payloads: list[dict] = []
        self.instructions: list[str] = []
        self._handler = handler

    def complete(self, instruction: str, payload: dict, schema: dict, *, kind: str) -> dict:
        assert kind == 'voice'
        self.calls += 1
        self.instructions.append(instruction)
        self.payloads.append(payload)
        return self._handler(self.calls, instruction, payload, schema)


def _setup_project(root: Path, *, goal: bool = False) -> Project:
    ch1_text = (
        'Người kể dẫn chuyện dài hơn mười hai ký tự. '
        'A: "Ừ." '
        'A: "Ta không bao giờ tha thứ cho kẻ phản bội đâu!" '
        'A: "Ngươi nghĩ mình đủ tư cách bước vào đại điện sao?" '
        'A: "Hãy nhớ lấy lời thề đêm nay dưới ánh trăng tàn." '
        'A: "Lời cuối cùng ta nói với ngươi là đừng quay lại nữa." '
        'B: "Xin bình tĩnh lại đi."'
    )
    ch2_text = 'C: "Chương bị loại không được gửi mẫu thoại."'
    source = root / 'book.txt'
    source.write_text(f'{ch1_text}\n{ch2_text}', encoding='utf-8')
    project = Project(root / 'project', create=True)
    if goal:
        project.set_setting('goal_mode', '1')
    project.import_book(source, [
        DraftChapter('Chương 1', ch1_text),
        DraftChapter('Chương 2', ch2_text),
    ])
    with project.db:
        # Locate offsets accurately inside ch1_text.
        p0 = 0
        p1 = ch1_text.index('A: "Ừ."')
        p2 = ch1_text.index('A: "Ta không')
        p3 = ch1_text.index('A: "Ngươi nghĩ')
        p4 = ch1_text.index('A: "Hãy nhớ')
        p5 = ch1_text.index('A: "Lời cuối')
        p6 = ch1_text.index('B: "Xin')
        project.apply_analysis(
            1, 0, len(ch1_text),
            [
                AnalysisSpan(p0, p1, 'narrator', ''),
                AnalysisSpan(p1, p2, 'character', 'Anh'),
                AnalysisSpan(p2, p3, 'character', 'Anh'),
                AnalysisSpan(p3, p4, 'character', 'Anh'),
                AnalysisSpan(p4, p5, 'character', 'Anh'),
                AnalysisSpan(p5, p6, 'character', 'Anh'),
                AnalysisSpan(p6, len(ch1_text), 'character', 'Bình'),
            ],
            [], {},
        )
        project.apply_analysis(
            2, 0, len(ch2_text),
            [AnalysisSpan(0, len(ch2_text), 'character', 'Cường')],
            [], {},
        )
        project.db.execute('UPDATE chapters SET included=0 WHERE id=2')
        project.save_generated(1, 'vi', {
            span.id: (
                'Bản dịch người kể dẫn chuyện rất rõ ràng.' if i == 0 else
                'Ừ.' if i == 1 else
                'Ta tuyệt đối không tha thứ cho kẻ phản bội!' if i == 2 else
                'Ngươi nghĩ mình có tư cách bước vào đại điện sao?' if i == 3 else
                'Hãy khắc ghi lời thề đêm nay dưới ánh trăng!' if i == 4 else
                'Lời cuối cùng là ngươi đừng bao giờ quay trở lại!' if i == 5 else
                'Xin hãy giữ bình tĩnh trước đã.'
            )
            for i, span in enumerate(project.spans(1))
        })
    return project


def test_batched_voice_proposal_includes_bounded_translated_samples_and_only_relevant_new_roles(
    tmp_path: Path,
) -> None:
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        assert set(roles) == {'narrator', 'character:1', 'character:2'}

        # Locked narrator and valid unlocked character:2 must stay preserved and out of `missing`.
        project.set_voice('vi', 'narrator', 'vieneu:old-model', 'custom_locked', True)
        project.set_voice('vi', 'character:2', 'vieneu:default', 'vi_binh', False)

        endpoint = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': role, 'voice': 'vi_chi'} for role in payload['roles']],
            }
        )
        project.allow_endpoint(endpoint.config.base_url)

        propose_voices(
            project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint,
        )

        assert endpoint.calls == 1
        payload = endpoint.payloads[0]
        assert payload['language'] == 'vi'
        assert payload['roles'] == {'character:1': 'Anh'}
        assert payload['voices'] == {v.id: v.label for v in _CATALOG}
        assert payload['already_used'] == ['vi_binh']

        samples = payload['samples']['character:1']
        # Substantive translated lines preferred (skips 'Ừ.'), capped at 3 spread samples.
        assert len(samples) == 3
        assert 'Ừ.' not in samples
        assert 'Ta tuyệt đối không tha thứ cho kẻ phản bội!' == samples[0]
        assert samples[1] == 'Hãy khắc ghi lời thề đêm nay dưới ánh trăng!'
        assert 'Lời cuối cùng là ngươi đừng bao giờ quay trở lại!' == samples[2]

        assignments = project.voice_assignments('vi', 'vieneu')
        assert assignments['narrator'] == ('vieneu:old-model', 'custom_locked', True)
        assert assignments['character:2'] == ('vieneu:default', 'vi_binh', False)
        assert assignments['character:1'] == ('vieneu:default', 'vi_chi', False)
        assert voice_work_state(project, 'vi') == 'done'
        assert not has_uncertain_voice(project, 'vi')


def test_representative_dialogue_clips_long_lines_and_respects_total_budget(tmp_path: Path) -> None:
    long_line = ('Đây là một câu thoại rất dài để kiểm tra giới hạn ký tự. ' * 8).strip()
    chapters = [DraftChapter(f'Ch {i}', f'Nhân vật {i}: "{long_line}"') for i in range(1, 51)]
    source = tmp_path / 'big.txt'
    source.write_text('\n'.join(ch.text for ch in chapters), encoding='utf-8')
    with Project(tmp_path / 'project', create=True) as project:
        project.import_book(source, chapters)
        with project.db:
            for ch in project.chapters():
                project.apply_analysis(
                    ch.id, 0, len(ch.text),
                    [AnalysisSpan(0, len(ch.text), 'character', f'NV{ch.id}')],
                    [], {},
                )
        roles = [f'character:{i}' for i in range(1, 51)]
        samples = representative_dialogue(project, 'original', roles)
        assert set(samples) == set(roles)
        assert all(len(lines) == 1 for lines in samples.values())
        assert all(len(lines[0]) <= 180 and lines[0].endswith('…') for lines in samples.values())
        assert sum(len(line) for lines in samples.values() for line in lines) <= 6000


def test_local_only_path_preserves_locked_and_valid_bindings_without_consent(tmp_path: Path) -> None:
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        project.set_voice('vi', 'narrator', 'vieneu:default', 'vi_an', True)
        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=None)
        assignments = project.voice_assignments('vi', 'vieneu')
        assert assignments['narrator'] == ('vieneu:default', 'vi_an', True)
        assert assignments['character:1'][1] != 'vi_an'
        assert assignments['character:2'][1] not in {'vi_an', assignments['character:1'][1]}
        assert assignments['character:1'][2] is False
        assert project.setting('quick_voice_approved') == ''


@pytest.mark.parametrize('series', [False, True])
def test_voice_proposal_ignores_other_engine_locks_and_preserves_each_engine(
    tmp_path: Path, series: bool,
) -> None:
    catalog = [
        Voice('omni-narrator', 'Người kể', 'vi'),
        Voice('omni-anh', 'Anh', 'vi'),
        Voice('omni-binh', 'Bình', 'vi'),
    ]
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        if series:
            source = tmp_path / 'volume-two.txt'
            source.write_text('The second volume.', encoding='utf-8')
            project.append_volume(source, [DraftChapter('Tập 2', 'The second volume.')])
        project.set_voice('vi', 'narrator', 'omnivoice:default', 'omni-narrator', True)
        for role, voice in zip(roles, _CATALOG):
            project.set_voice('vi', role, 'vieneu:default', voice.id, True)
        saved_vieneu = project.voice_assignments('vi', 'vieneu')
        endpoint = _FakeEndpoint(lambda *_: {'assignments': [
            {'role': 'character:1', 'voice': 'omni-anh'},
            {'role': 'character:2', 'voice': 'omni-binh'},
        ]})
        project.allow_endpoint(endpoint.config.base_url)

        propose_voices(project, 'vi', 'omnivoice:default', catalog, roles, chat=endpoint)

        assert endpoint.calls == 1
        assert endpoint.payloads[0]['roles'] == {'character:1': 'Anh', 'character:2': 'Bình'}
        assert endpoint.payloads[0]['already_used'] == ['omni-narrator']
        saved_omni = project.voice_assignments('vi', 'omnivoice')
        assert saved_omni == {
            'narrator': ('omnivoice:default', 'omni-narrator', True),
            'character:1': ('omnivoice:default', 'omni-anh', False),
            'character:2': ('omnivoice:default', 'omni-binh', False),
        }
        assert project.voice_assignments('vi', 'vieneu') == saved_vieneu

        propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint)
        assert endpoint.calls == 1
        assert project.voice_assignments('vi', 'vieneu') == saved_vieneu
        assert project.voice_assignments('vi', 'omnivoice') == saved_omni


def test_propose_voices_enforces_host_consent_before_any_receipt_or_call(tmp_path: Path) -> None:
    with _setup_project(tmp_path) as project:
        endpoint = _FakeEndpoint(lambda *_a: {'assignments': []})
        with pytest.raises(ValueError, match='Cần cấp quyền'):
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, voice_roles(project), chat=endpoint)
        assert endpoint.calls == 0
        assert voice_work_state(project, 'vi') == 'pending'
        assert not has_uncertain_voice(project, 'vi')


@pytest.mark.parametrize('goal', [False, True])
def test_uncertain_voice_call_persists_across_restart_and_blocks_silent_retry(
    tmp_path: Path, goal: bool,
) -> None:
    def fail_uncertain(*_a):
        raise ChatError('Chat request timed out after sending', uncertain=True)

    with _setup_project(tmp_path, goal=goal) as project:
        roles = voice_roles(project)
        endpoint1 = _FakeEndpoint(fail_uncertain)
        project.allow_endpoint(endpoint1.config.base_url)

        with pytest.raises(UncertainError, match='Xác nhận trước khi gửi lại'):
            propose_voices(project, 'vi', 'vieneu:default', _CATALOG, roles, chat=endpoint1)

        assert endpoint1.calls == 1
        assert has_uncertain_voice(project, 'vi')
        assert voice_work_state(project, 'vi') == 'uncertain'
        assert project.voice_assignments('vi', 'vieneu') == {}

    # Reopen project to simulate restart: silent retry must still be blocked.
    with Project(tmp_path / 'project') as reopened:
        assert has_uncertain_voice(reopened, 'vi')
        roles = voice_roles(reopened)
        endpoint2 = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': r, 'voice': _CATALOG[idx % len(_CATALOG)].id}
                                for idx, r in enumerate(payload['roles'])],
            }
        )
        with pytest.raises(UncertainError, match='Xác nhận trước khi gửi lại'):
            propose_voices(
                reopened, 'vi', 'vieneu:default', _CATALOG, roles,
                chat=endpoint2, retry_uncertain=False,
            )
        assert endpoint2.calls == 0

        # Explicit retry executes once and clears the uncertain receipt.
        propose_voices(
            reopened, 'vi', 'vieneu:default', _CATALOG, roles,
            chat=endpoint2, retry_uncertain=True,
        )
        assert endpoint2.calls == 1
        assert not has_uncertain_voice(reopened, 'vi')
        assert voice_work_state(reopened, 'vi') == 'done'
        assert set(reopened.voice_assignments('vi', 'vieneu')) == set(roles)
        assert all(not locked for _, _, locked in reopened.voice_assignments('vi', 'vieneu').values())
        assert reopened.setting('quick_voice_approved') == ''


def test_deterministic_schema_failure_marks_failed_not_uncertain(tmp_path: Path) -> None:
    def bad_schema(*_a):
        raise ChatSchemaError('at $: missing required keys: assignments')

    with _setup_project(tmp_path) as project:
        endpoint = _FakeEndpoint(bad_schema)
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(ChatSchemaError):
            propose_voices(
                project, 'vi', 'vieneu:default', _CATALOG, voice_roles(project), chat=endpoint,
            )
        assert endpoint.calls == 4
        assert voice_work_state(project, 'vi') == 'failed'
        assert not has_uncertain_voice(project, 'vi')


def test_runner_propose_voices_reuses_voice_selection_with_retry_uncertain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from story_audiobook.local_tts import TtsConfig

    class _DummySession:
        def __init__(self, _config: TtsConfig) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args) -> None:
            return None

        def voices(self, _language: str) -> list[Voice]:
            return _CATALOG

    monkeypatch.setattr('story_audiobook.backend.TtsSession', _DummySession)
    model_dir = tmp_path / 'tts'
    model_dir.mkdir()
    (model_dir / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    tts = TtsConfig(engine='kokoro', python=Path(sys.executable), model=model_dir)

    with _setup_project(tmp_path) as project:
        endpoint = _FakeEndpoint(lambda *_a: (_ for _ in ()).throw(
            ChatError('Disconnected', uncertain=True)
        ))
        project.allow_endpoint(endpoint.config.base_url)
        with pytest.raises(UncertainError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=endpoint)
        assert has_uncertain_voice(project, 'vi')

        ok = _FakeEndpoint(
            lambda _c, _i, payload, _s: {
                'assignments': [{'role': r, 'voice': _CATALOG[idx % len(_CATALOG)].id}
                                for idx, r in enumerate(payload['roles'])],
            }
        )
        with pytest.raises(UncertainError):
            Runner(project).propose_voices('vi', tts, 'vi-VN', chat=ok)
        assert ok.calls == 0

        Runner(project).propose_voices('vi', tts, 'vi-VN', chat=ok, retry_uncertain=True)
        assert ok.calls == 1
        assert not has_uncertain_voice(project, 'vi')


def test_omnivoice_design_resumes_without_resending_chat_or_replacing_saved_voices(tmp_path: Path) -> None:
    created: list[Voice] = []

    class Session:
        def voices(self, language):
            return [voice for voice in created if voice.language == language]

        def create_voice(self, label, language, text, *, instruct):
            voice = Voice(f'voice-{len(created) + 1}', label, language)
            created.append(voice)
            return voice, tmp_path / 'reference.wav'

    class Endpoint(_FakeEndpoint):
        def complete(self, instruction, payload, schema, *, kind):
            self.calls += 1
            assert set(payload['roles']) == {'character:1', 'character:2'}
            return {'designs': [
                {'role': role, 'gender': '', 'age': '', 'pitch': 'high pitch', 'sample': 'Một đoạn mẫu dài.'}
                for role in payload['roles']
            ]}

    endpoint = Endpoint(None)
    opts = dict(retry_uncertain=False, progress=lambda _: None, volume_id=None)
    with _setup_project(tmp_path) as project:
        roles = voice_roles(project)
        project.set_voice('vi', 'narrator', 'omnivoice:earlier-model', 'locked-ref', True)
        for role, voice in zip(roles, _CATALOG):
            project.set_voice('vi', role, 'vieneu:default', voice.id, True)
        saved_vieneu = project.voice_assignments('vi', 'vieneu')
        session = Session()
        with pytest.raises(ValueError, match='Cần cấp quyền'):
            design_omni_voices(project, 'vi', 'vi', 'omnivoice:default', session, roles,
                               chat=endpoint, pause=lambda: False, **opts)
        assert endpoint.calls == 0
        project.allow_endpoint(endpoint.config.base_url)
        design_omni_voices(project, 'vi', 'vi', 'omnivoice:default', session, roles,
                           chat=endpoint, pause=lambda: bool(created), **opts)
        assert len(created) == 1 and not has_uncertain_voice(project, 'vi')
    with Project(tmp_path / 'project') as reopened:
        design_omni_voices(reopened, 'vi', 'vi', 'omnivoice:default', Session(), voice_roles(reopened),
                           chat=None, pause=lambda: False, **opts)
        assert endpoint.calls == 1
        assert reopened.voice_assignments('vi', 'omnivoice') == {
            'narrator': ('omnivoice:earlier-model', 'locked-ref', True),
            'character:1': ('omnivoice:default', 'voice-1', False),
            'character:2': ('omnivoice:default', 'voice-2', False),
        }
        assert reopened.voice_assignments('vi', 'vieneu') == saved_vieneu
