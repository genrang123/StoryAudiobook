import sys
from pathlib import Path
import pytest

from story_audiobook.speech import local_tts
from story_audiobook.pipeline.backend import Runner
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project



def test_audio_uses_selected_engine_assignments_and_keeps_model_catalog_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_dir = tmp_path / 'tts'
    model_dir.mkdir()
    (model_dir / 'tokens.txt').write_text('a 1\n', encoding='utf-8')
    tts = local_tts.TtsConfig(engine='kokoro', python=Path(sys.executable), model=model_dir)
    identity = local_tts.model_identity(tts)
    calls: list[tuple[str, str]] = []

    class Session:
        def __init__(self, config):
            assert config == tts

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def voices(self, language):
            return [local_tts.Voice(voice, voice, language) for voice in ('current-narrator', 'current-alice')]

        def synthesize(self, text, voice, _language, output):
            calls.append((text, voice))
            output.write_bytes(b'WAV')

    def encode(clips, output, *, pauses_ms):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b''.join(clip.read_bytes() for clip in clips))

    monkeypatch.setattr('story_audiobook.pipeline.backend.TtsSession', Session)
    monkeypatch.setattr('story_audiobook.pipeline.backend.encode_chapter', encode)
    narration, dialogue = 'The door opened. ', 'Alice spoke.'
    with Project(tmp_path / 'project', create=True) as project:
        project.edit_chapters([DraftChapter('Chapter', narration + dialogue)])
        chapter = project.chapters()[0]
        with project.db:
            project.apply_analysis(chapter.id, 0, len(chapter.text), [
                AnalysisSpan(0, len(narration), 'narrator', ''),
                AnalysisSpan(len(narration), len(chapter.text), 'character', 'Alice'),
            ], [], {})
        for role in ('narrator', 'character:1'):
            project.set_voice('original', role, 'vieneu:default', 'legacy-voice', True)
        saved_vieneu = project.voice_assignments('original', 'vieneu')
        runner = Runner(project)

        assert runner.audio_collisions('original', 'kokoro') == []
        collisions = runner.audio_collisions('original', 'vieneu')
        assert len(collisions) == 1 and 'Alice' in collisions[0]
        with pytest.raises(ValueError, match='còn vai chưa có giọng hợp lệ'):
            runner.run('audio', 'original', chapter.id, tts=tts, language='en')
        assert calls == []

        project.set_voice('original', 'narrator', identity, 'current-narrator', True)
        project.set_voice('original', 'character:1', identity, 'current-alice', True)
        assert runner.audio_collisions('original', 'kokoro') == []
        runner.run('audio', 'original', chapter.id, tts=tts, language='en')
        assert calls == [(narration, 'current-narrator'), (dialogue, 'current-alice')]
        assert project.voice_assignments('original', 'vieneu') == saved_vieneu

        for model, voice in ((identity + '-changed', 'current-narrator'), (identity, 'not-in-catalog')):
            project.set_voice('original', 'narrator', model, voice, True)
            with pytest.raises(ValueError, match='còn vai chưa có giọng hợp lệ'):
                runner.run('audio', 'original', chapter.id, tts=tts, language='en')
        assert len(calls) == 2
