from pathlib import Path

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project, StoryFact


def test_reanalysis_keeps_manual_speaker_translation_and_source(tmp_path: Path) -> None:
    original = tmp_path / 'original.txt'
    original.write_text('A😀 nói: «Chào».', encoding='utf-8')
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        project.import_book(original, [DraftChapter('Mở đầu', 'A😀 nói: «Chào».')])
        chapter = project.chapters()[0]
        with project.db:
            project.apply_analysis(chapter.id, 0, len(chapter.text), [
                AnalysisSpan(0, 8, 'narrator', ''),
                AnalysisSpan(8, len(chapter.text), 'character', 'A'),
            ], [StoryFact(8, len(chapter.text), 'diễn biến', 'A chào', 'explicit')], {})
        dialogue = project.spans(chapter.id)[1]
        project.set_speaker(dialogue.id, 'unknown', None)
        project.set_translation(dialogue.id, 'en', '«Hello.»')
        project.set_translation(dialogue.id, 'zh', '「你好。」')
        with project.db:
            project.apply_analysis(chapter.id, 0, len(chapter.text), [
                AnalysisSpan(0, len(chapter.text), 'narrator', ''),
            ], [], {})
    with Project(root) as reopened:
        assert reopened.chapters()[0].text == original.read_text(encoding='utf-8')
        dialogue_again = reopened.spans(chapter.id, 'en')[-1]
        assert (dialogue_again.id, dialogue_again.role, dialogue_again.translation) == (
            dialogue.id, 'unknown', '«Hello.»')
        assert reopened.spans(chapter.id, 'zh')[-1].translation == '「你好。」'
        with pytest.raises(ValueError, match='đang mở'):
            Project(root)
