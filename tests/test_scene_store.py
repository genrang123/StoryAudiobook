import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from test_volume_runs import V8_TO_V6


TEXT = '😀A B C D E! Linh nói.'


def _analyzed_book(project: Project) -> None:
    project.edit_chapters([DraftChapter('Một', TEXT), DraftChapter('Hai', TEXT)])
    with project.db:
        for chapter in (1, 2):
            project.apply_analysis(chapter, 0, len(TEXT), [
                AnalysisSpan(0, 3, 'review', ''),
                AnalysisSpan(3, 5, 'review', ''),
                AnalysisSpan(5, 7, 'review', ''),
                AnalysisSpan(7, 9, 'review', ''),
                AnalysisSpan(9, 12, 'unknown', ''),
                AnalysisSpan(12, len(TEXT), 'character', 'Linh'),
            ], [], {})


@pytest.mark.parametrize('version', [1, 2])
def test_legacy_project_keeps_manual_work_and_remembers_abstention(tmp_path: Path, version: int) -> None:
    with Project(tmp_path, create=True) as project:
        _analyzed_book(project)
        first, manual, edited, last, *_ = project.spans(1)
        project.set_speaker(manual.id, 'review', None)
        project.set_translation(edited.id, 'zh', '手工翻译')
        with project.db:
            project.replace_reading_pauses(1, 'original', 0, {3: 'longer'})
            project.db.execute("INSERT INTO audio VALUES (1,'original','old',1)")

    audio = tmp_path / 'audio' / 'original' / '0001.mp3'
    audio.parent.mkdir(parents=True)
    audio.touch()
    with closing(sqlite3.connect(tmp_path / 'project.db')) as legacy, legacy:
        legacy.executescript(V8_TO_V6)
        legacy.execute('DROP TABLE scene_results')
        legacy.execute('DROP INDEX scene_review_spans')
        if version == 1:
            legacy.execute('DROP TABLE reading_pauses')
        legacy.execute(f'PRAGMA user_version = {version}')

    with Project(tmp_path) as project:
        assert project.chapters()[0].text == TEXT
        assert [s.id for s in project.scene_targets(1)] == [first.id, last.id]
        assert project.spans(1)[1].manual
        assert project.spans(1, 'zh')[2].translation == '手工翻译'
        assert project.audio_current(1, 'original') == (version == 2)
        if version == 2:
            assert project.reading_pauses(1, 'original') == {(0, 3): 'longer'}
        lin = project.characters()[0][0]
        with project.db:
            project.save_scene_result(1, first.id, None, None, None)
            project.save_scene_result(1, first.id, lin, 12, 16)
        assert project.audio_current(1, 'original') == (version == 2)

    with Project(tmp_path) as project:
        assert [s.id for s in project.scene_targets(1)] == [last.id]
        assert project.spans(1)[0].role == 'review'
        assert project.scene_evidence(first.id) == ''


def test_scene_result_rechecks_protection_and_invalidates_affected_outputs(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as project:
        _analyzed_book(project)
        first, manual, edited, *_ = project.scene_targets(1)
        lin = project.characters()[0][0]
        project.set_speaker(manual.id, 'review', None)
        project.set_translation(edited.id, 'zh', '不自动修改')
        with project.db:
            project.save_generated(1, 'vi', {first.id: 'Lời chưa rõ người nói'})
            project.replace_reading_pauses(1, 'vi', first.id, {3: 'shorter'})
            project.replace_reading_pauses(1, 'original', 0, {3: 'longer'})
            project.db.executemany('INSERT INTO chapter_runs VALUES (?,?,?,?)', [
                (1, 'analyze', '', 'done'), (1, 'translate', 'vi', 'failed'),
                (1, 'audio', 'original', 'failed'), (2, 'translate', 'vi', 'failed'),
            ])
            project.db.executemany('INSERT INTO audio VALUES (?,?,?,1)', [
                (1, 'original', 'original'), (1, 'vi', 'translated'), (2, 'original', 'other'),
            ])
            project.save_scene_result(1, manual.id, lin, 12, 16)
            project.save_scene_result(1, edited.id, lin, 12, 16)
            project.save_scene_result(2, first.id, lin, 12, 16)
        for chapter, version in ((1, 'original'), (1, 'vi'), (2, 'original')):
            audio = project.audio_path(chapter, version)
            audio.parent.mkdir(parents=True, exist_ok=True)
            audio.touch()
        assert project.audio_current(1, 'original')
        assert project.spans(1)[0].role == 'review'
        assert project.scene_evidence(manual.id) == project.scene_evidence(edited.id) == ''

        with project.db:
            project.save_scene_result(1, first.id, lin, 12, 16)
        resolved, manual_review, edited_review, *_ = project.spans(1, 'vi')
        assert (resolved.character_id, resolved.role, resolved.manual) == (lin, 'character', False)
        assert resolved.stale and resolved.translation == 'Lời chưa rõ người nói'
        assert manual_review.role == edited_review.role == 'review'
        assert project.spans(1, 'zh')[2].translation == '不自动修改'
        assert not project.spans(1, 'zh')[2].stale
        assert project.scene_evidence(first.id) == 'Linh'
        assert project.reading_pauses(1, 'vi') == {}
        assert project.reading_pauses(1, 'original') == {(0, 3): 'longer'}
        assert project.status(1, 'analyze', '') == 'done'
        assert project.status(1, 'translate', 'vi') == 'pending'
        assert project.status(1, 'audio', 'original') == 'pending'
        assert project.status(2, 'translate', 'vi') == 'failed'
        assert not project.audio_current(1, 'original')
        assert not project.audio_current(1, 'vi')
        assert project.audio_current(2, 'original')

    with Project(tmp_path) as project:
        assert project.scene_evidence(first.id) == 'Linh'
        project.set_speaker(first.id, 'unknown', None)
        assert project.scene_evidence(first.id) == ''


def test_scene_result_keeps_caller_transaction_and_rejects_bad_offsets(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as project:
        _analyzed_book(project)
        first = project.scene_targets(1)[0]
        lin = project.characters()[0][0]
        with pytest.raises(ValueError, match='nguyên văn'):
            with project.db:
                project.save_scene_result(1, first.id, lin, 12, len(TEXT) + 1)
        assert project.scene_targets(1)[0] == first
        with pytest.raises(RuntimeError, match='rollback'):
            with project.db:
                project.save_scene_result(1, first.id, lin, 12, 16)
                assert project.scene_evidence(first.id) == 'Linh'
                raise RuntimeError('rollback')
        assert project.scene_targets(1)[0] == first
        assert project.scene_evidence(first.id) == ''


def test_reanalysis_only_clears_results_for_changed_spans(tmp_path: Path) -> None:
    with Project(tmp_path, create=True) as project:
        _analyzed_book(project)
        first, second, *_ = project.scene_targets(1)
        lin = project.characters()[0][0]
        with project.db:
            project.save_scene_result(1, first.id, lin, 12, 16)
            project.save_scene_result(1, second.id, None, None, None)
            project.apply_analysis(1, 0, 5, [
                AnalysisSpan(0, 3, 'review', ''), AnalysisSpan(3, 5, 'review', ''),
            ], [], {})
        assert [s.id for s in project.scene_targets(1)][:1] == [first.id]
        assert second.id not in {s.id for s in project.scene_targets(1)}
        assert project.scene_evidence(first.id) == ''
        with project.db:
            project.save_scene_result(1, first.id, lin, 12, 16)
            project.apply_analysis(1, 0, 5, [AnalysisSpan(0, 5, 'review', '')], [], {})
        assert project.scene_targets(1)[0].text == '😀A B '
        assert project.scene_evidence(first.id) == ''
