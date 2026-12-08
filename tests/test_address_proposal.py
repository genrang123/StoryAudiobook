import pytest

from story_audiobook.pipeline.address_proposal import propose_address
from story_audiobook.projects.address_rules import list_address_rules
from story_audiobook.pipeline.backend import UncertainError
from story_audiobook.chat.chat_client import ChatConfig, ChatError
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project


def test_seed_after_identity_handles_disconnect_and_persists_once(tmp_path):
    class Endpoint:
        config = ChatConfig('http://127.0.0.1:8877/v1', 'fixture')
        calls = 0

        def complete(self, prompt, payload, schema, *, kind):
            assert kind == 'address'
            self.calls += 1
            if self.calls == 1:
                raise ChatError('timeout', uncertain=True)
            return {'rules': [{'pair': row['pair'], 'self_term': 'tôi', 'address_term': 'cậu'} for row in payload['pairs']]}

    root = tmp_path / 'book'
    chat = Endpoint()
    with Project(root, create=True) as project:
        text = 'Come here. Wait.'
        project.edit_chapters([DraftChapter('1', text)])
        project.allow_endpoint(chat.config.base_url)
        with project.db:
            project.apply_analysis(1, 0, len(text), [AnalysisSpan(0, 11, 'character', 'Ayanokouji', 'character', 'Horikita Suzune'),
                                                    AnalysisSpan(11, len(text), 'character', 'Ayanokouji', 'character', 'Horikita Suzune')], [], {})
        with pytest.raises(UncertainError):
            propose_address(project, project.chapters(), 'vi', chat, False, lambda: False, lambda _: None)
    with Project(root) as project:
        args = (project, project.chapters(), 'vi', chat)
        with pytest.raises(UncertainError):
            propose_address(*args, False, lambda: False, lambda _: None)
        for retry in [True, False]:
            propose_address(*args, retry, lambda: False, lambda _: None)
        assert [(r.self_term, r.address_term) for r in list_address_rules(project, 'vi')] == [('tôi', 'cậu')]
        assert chat.calls == 2


def test_more_than_one_batch_resumes_without_resending_unclear_pairs(tmp_path):
    calls = []

    class Endpoint:
        config = ChatConfig('http://127.0.0.1:8877/v1', 'fixture')

        def complete(self, prompt, payload, schema, *, kind):
            calls.append([row['listener'] for row in payload['pairs']])
            return {'rules': [{'pair': row['pair'], 'self_term': '',
                               'address_term': '' if row['listener'] == 'Friend0' else 'cậu'}
                              for row in payload['pairs']]}

    chat = Endpoint()
    root = tmp_path / 'book'
    with Project(root, create=True) as project:
        turns = ['Hi. ' for _ in range(52)]
        project.edit_chapters([DraftChapter('1', ''.join(turns))])
        project.allow_endpoint(chat.config.base_url)
        with project.db:
            spans = [AnalysisSpan(4*i, 4*i+4, 'character', 'Mai', 'character', f'Friend{i//2}') for i in range(52)]
            project.apply_analysis(1, 0, 208, spans, [], {})
        propose_address(project, project.chapters(), 'vi', chat, False, lambda: bool(calls), lambda _: None)
        assert len(calls) == 1 and len(calls[0]) == 24
    with Project(root) as project:
        for _ in range(2):
            propose_address(project, project.chapters(), 'vi', chat, False, lambda: False, lambda _: None)
        assert [len(batch) for batch in calls] == [24, 2]
        assert set(calls[0]).isdisjoint(calls[1])
        assert len(list_address_rules(project, 'vi')) == 25


@pytest.mark.parametrize('goal', [False, True])
def test_output_limit_stops_address_proposal_before_duplicate_send(tmp_path, goal):
    class Endpoint:
        config = ChatConfig('http://127.0.0.1:8877/v1', 'fixture')
        calls = 0

        def complete(self, prompt, payload, schema, *, kind):
            self.calls += 1
            raise ChatError('Chat response reached output token limit')

    chat = Endpoint()
    with Project(tmp_path / 'book', create=True) as project:
        project.set_setting('goal_mode', '1' if goal else '0')
        text = 'Come here. Wait.'
        project.edit_chapters([DraftChapter('1', text)])
        project.allow_endpoint(chat.config.base_url)
        with project.db:
            project.apply_analysis(1, 0, len(text), [
                AnalysisSpan(0, 11, 'character', 'Alice', 'character', 'Bob'),
                AnalysisSpan(11, len(text), 'character', 'Alice', 'character', 'Bob')], [], {})
        with pytest.raises(ChatError, match='output token limit'):
            propose_address(project, project.chapters(), 'vi', chat, False, lambda: False, lambda _: None)
        assert chat.calls == 1
        assert list_address_rules(project, 'vi') == []
        assert project.db.execute("SELECT state FROM work WHERE chapter=1 AND kind='address' AND version='vi'").fetchall() == [
            ('failed',)]
