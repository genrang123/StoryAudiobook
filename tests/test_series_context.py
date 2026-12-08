from __future__ import annotations

import json
from pathlib import Path

from story_audiobook.projects import series_context
from story_audiobook.pipeline.backend import Runner
from story_audiobook.chat.chat_client import ChatConfig
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import Project


class Endpoint:
    config = ChatConfig('http://127.0.0.1:8765/v1', 'fixture')

    def __init__(self):
        self.calls = []

    def complete(self, instruction, payload, schema, *, kind):
        self.calls.append((kind, payload))
        if kind == 'reconcile':
            return {'mappings': []}
        if kind == 'script_translation':
            assert all('text_vi' not in row for row in payload['segments'])
            return {'translations': [{'id': row['id'], 'text_vi': 'Bản dịch của chương.'}
                                     for row in payload['segments']]}
        assert kind == 'script'
        if 'allowed_fields' in payload:
            return {'patches': []}
        title = payload['chapter']
        facts = {'Gate': ('diễn biến', 'The gate fell.'), 'Oath': ('quan hệ', 'The rivals became allies.'),
                 'Crown': ('diễn biến', 'The crown was hidden.'), 'Dawn': ('diễn biến', 'The heir returned.')}
        fact = facts.get(title)
        return {
            'pov_type': 'third_person', 'pov_character_id': None,
            'segments': [{
                'first': 1, 'last': len(payload['sentences']), 'type': 'narration',
                'speaker_id': 'SYS_NARRATOR', 'emotion': 'neutral',
                'pov_type': 'third_person', 'pov_character_id': None,
                'addressee_kind': 'unknown', 'addressee_id': None,
            }],
            'temp_entities': [], 'aliases': [], 'pauses': [], 'facts': [
                {'sentence': 1, 'quote': payload['sentences'][0]['text'], 'kind': fact[0],
                 'claim': fact[1], 'provenance': 'inferred' if title == 'Oath' else 'stated'}
            ] if fact else [],
        }


def append(project, tmp_path, *chapters):
    path = tmp_path / (chapters[0][0] + '.txt')
    path.write_text('\n'.join(text for _, text in chapters), encoding='utf-8')
    return project.append_volume(path, [DraftChapter(title, text) for title, text in chapters])


def test_requests_cross_only_completed_volume_boundaries(tmp_path: Path):
    with Project(tmp_path / 'project', create=True) as project:
        append(project, tmp_path, ('Gate', 'Gate source only.'), ('Oath', 'Oath source only.'))
        append(project, tmp_path, ('Crown', 'Crown source only.'))
        append(project, tmp_path, ('Dawn', 'Dawn source only.'))
        chat = Endpoint()
        project.allow_endpoint(chat.config.base_url)
        Runner(project).analyze_chapters(project.chapters()[::-1], chat)
        payloads = [p for kind, p in chat.calls if kind == 'script']
        assert [kind for kind, _ in chat.calls] == ['script'] * 4
        Runner(project).translate_chapters(project.chapters(), chat, 'vi')
        assert [kind for kind, _ in chat.calls] == ['script'] * 4 + ['script_translation'] * 4
        assert [p['chapter'] for p in payloads] == ['Gate', 'Oath', 'Crown', 'Dawn']
        assert all('earlier_volume_background' not in p for p in payloads[:2])
        recap = payloads[2]['earlier_volume_background']
        assert 'The rivals became allies.' in recap and 'The gate fell.' in recap
        assert 'The crown was hidden.' not in json.dumps(payloads[2])
        assert 'The crown was hidden.' in payloads[3]['earlier_volume_background']
        assert 'The heir returned.' not in json.dumps(payloads[3])
        for index, payload in enumerate(payloads):
            for future in project.chapters()[index + 1:]:
                assert future.text not in json.dumps(payload)
        assert 'suy luận' in series_context.volume_summary(project, 1)

    with Project(tmp_path / 'project') as project:
        chat = Endpoint()
        runner = Runner(project)
        runner.analyze_chapters(project.chapters(), chat)
        runner.run('translate', 'vi', 1, chat=chat)
        runner.run('translate', 'vi', 3, chat=chat)
        assert chat.calls == []
        assert project.status(3, 'translate', 'vi') == 'done'
        assert series_context.earlier_background(project, 2)['earlier_volume_background'] == recap
        with project.db:
            project.db.execute("UPDATE facts SET claim='Gate rebuilt.' WHERE chapter=1")
        refreshed = series_context.earlier_background(project, 2)['earlier_volume_background']
        assert 'Gate rebuilt.' in refreshed and 'The gate fell.' not in refreshed
        assert 'The heir returned.' not in refreshed


def test_reopen_builds_missing_recap_from_completed_script_without_new_request(tmp_path: Path):
    opening = 'A courier stole the seal.'
    closing = 'The crown was still missing.'
    with Project(tmp_path / 'project', create=True) as project:
        append(project, tmp_path, ('Courier', opening + ' ' * 320 + closing))
        chat = Endpoint()
        project.allow_endpoint(chat.config.base_url)
        runner = Runner(project)
        runner.analyze_chapters(project.chapters(), chat)
        saved = series_context.volume_summary(project, 1)
        assert opening in saved and closing in saved and 'trích đoạn' in saved
        with project.db:
            project.db.execute("DELETE FROM settings WHERE name='volume_summary:1'")

    with Project(tmp_path / 'project') as project:
        chat = Endpoint()
        runner = Runner(project)
        runner.run('analyze', '', 1, chat=chat)
        assert chat.calls == []
        append(project, tmp_path, ('Crown', 'Three.'))
        runner.run('analyze', '', 2, chat=chat)
        assert [kind for kind, _ in chat.calls] == ['script']
        assert saved in chat.calls[0][1]['earlier_volume_background']
        assert project.setting('volume_summary:1') == saved
        with project.db:
            project.db.execute("UPDATE work SET state='uncertain' WHERE chapter=1 AND kind='script'")
        with project.open_read_only() as reader:
            assert series_context.volume_summary(reader, 1) == ''
        append(project, tmp_path, ('Dawn', 'Four.'))
        runner.run('analyze', '', 3, chat=chat)
        latest = [payload for kind, payload in chat.calls if kind == 'script'][-1]
        assert opening not in latest.get('earlier_volume_background', '')
        assert closing not in latest.get('earlier_volume_background', '')
        assert project.setting('volume_summary:1') == ''


def test_many_facts_and_volumes_stay_bounded_in_actual_requests(tmp_path: Path):
    with Project(tmp_path / 'project', create=True) as project:
        chat = Endpoint()
        project.allow_endpoint(chat.config.base_url)
        for i in range(1, 7):
            append(project, tmp_path, (f'Chapter {i}', f'Volume {i}.'))
        runner = Runner(project)
        for chapter in project.chapters()[:-1]:
            runner.analyze_chapters([chapter], chat)
            with project.db:
                project.db.executemany('INSERT INTO facts VALUES (?,?,?,?,?,?,?)', (
                    (chapter.id, 0, 0, 1, kind, f'{chapter.id}:{n:03} ' + 'word ' * 120, 'explicit')
                    for kind in ('diễn biến', 'quan hệ', 'bối cảnh') for n in range(100)
                ))
            summary = series_context.volume_summary(project, chapter.volume_id)
            assert len(summary) <= 2000
            assert f'{chapter.id}:099' in summary
        runner.run('analyze', '', 6, chat=chat)
        runner.run('translate', 'vi', 6, chat=chat)
        assert [kind for kind, _ in chat.calls] == ['script'] * 6 + ['script_translation']
        payload = [payload for kind, payload in chat.calls if kind == 'script'][-1]
        background = payload['earlier_volume_background']
        assert len(background) <= 4800
        assert '5:099' in background and '1:099' not in background
        assert 'Mạch truyện cuối tập:' in background and 'Quan hệ:' in background


def test_earlier_recap_cannot_supply_a_script_citation(tmp_path: Path):
    class BadCitation(Endpoint):
        def complete(self, instruction, payload, schema, *, kind):
            result = super().complete(instruction, payload, schema, kind=kind)
            if kind == 'script' and payload.get('chapter') == 'Crown':
                attempts = [p for k, p in self.calls if k == 'script' and p.get('chapter') == 'Crown']
                if len(attempts) == 1:
                    result['facts'][0]['quote'] = 'The gate fell.'
            return result

    with Project(tmp_path / 'project', create=True) as project:
        append(project, tmp_path, ('Gate', 'One.'))
        append(project, tmp_path, ('Crown', 'Three.'))
        chat = BadCitation()
        project.allow_endpoint(chat.config.base_url)
        import pytest

        with pytest.raises(ValueError, match='Trích dẫn'):
            Runner(project).analyze_chapters(project.chapters(), chat)
        scripts = [payload for kind, payload in chat.calls if kind == 'script' and 'chapter' in payload]
        assert [payload['chapter'] for payload in scripts] == ['Gate', 'Crown']
        assert project.status(2, 'analyze', '') == 'failed'
        assert not project.spans(2, 'vi')
        assert [(title, evidence) for title, _, _, evidence, _ in project.facts()] == [('Gate', 'One.')]


def test_style_facts_are_preserved_in_volume_summary(tmp_path: Path):
    with Project(tmp_path / 'project', create=True) as project:
        append(project, tmp_path, ('Gate', 'Dry terse prose.'))
        chat = Endpoint()
        project.allow_endpoint(chat.config.base_url)
        Runner(project).analyze_chapters(project.chapters(), chat)
        with project.db:
            project.db.execute("INSERT INTO facts VALUES (1,0,0,4,'văn phong','Giọng kể khô gọn, câu ngắn','stated')")
            project.db.execute("INSERT INTO facts VALUES (1,0,0,4,'bối cảnh','Trời mưa tầm tã','stated')")
        summary = series_context.volume_summary(project, 1)
        assert 'Văn phong: Giọng kể khô gọn, câu ngắn' in summary
        assert 'Bối cảnh: Trời mưa tầm tã' in summary
