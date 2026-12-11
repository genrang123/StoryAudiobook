"""Project detail shares OmniVoice discovery only for the duration of one read."""

import json
from pathlib import Path
from unittest.mock import patch

from story_audiobook.projects.store import Project
from story_audiobook.web import WebService, service

from tests.test_web_omni_preset_crud import _create_project, _make_wav_bytes, _omnivoice_machine  # pyright: ignore[reportPrivateUsage]


def test_detail_scans_once_and_observes_external_retag(tmp_path: Path) -> None:
    library = tmp_path / 'library'
    library.mkdir()
    machine, _, voice_dir = _omnivoice_machine(tmp_path, library)
    root = _create_project(library, 'book')
    with Project(root) as project:
        project.set_setting('edition_tts_engine:vi', 'omnivoice')
    svc = WebService(library, machine=machine, installed_tts_fn=lambda _: {}, get_secret_fn=lambda _: '')
    try:
        svc.upload_omnivoice_voice(name='Lan', raw_samples={'neutral': _make_wav_bytes()},
                                   language='vi', supported_languages=['vi'])
        with patch.object(service, 'discover_voice_catalog', wraps=service.discover_voice_catalog) as discover:
            for expected in (True, False):
                if not expected:
                    manifest = voice_dir / 'Lan' / 'voice.json'
                    metadata = json.loads(manifest.read_text(encoding='utf-8'))
                    metadata['supported_languages'] = ['ja']
                    manifest.write_text(json.dumps(metadata), encoding='utf-8')
                discover.reset_mock()
                detail = svc.get_project_detail('book', volume_id=1)
                choice = next(item for item in detail['edition']['tts_engine_choices'] if item['id'] == 'omnivoice')
                assert choice['has_catalog_voices'] is expected
                assert sum(call.args[0] == 'omnivoice' for call in discover.call_args_list) == 1
    finally:
        svc.close()
