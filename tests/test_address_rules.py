import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from story_audiobook.projects.address_rules import (
    apply_address_rules,
    delete_address_rule,
    export_default_rules,
    import_default_rules,
    list_address_rules,
    resolve_address_rule,
    review_address_drift,
    scan_listener_pairs,
    seed_default_rules,
    set_listener,
    set_rule_approved,
    upsert_address_rule,
)
from story_audiobook.projects.importers import DraftChapter
from story_audiobook.projects.store import AnalysisSpan, Project
from test_volume_runs import V8_TO_V6


def _setup_dialogue_book(tmp_path: Path) -> tuple[Project, dict[str, int]]:
    ch1 = (
        'Ayanokouji nói với Suzune.\n'
        'Ayanokouji nói với Chabashira.\n'
        'Suzune đáp lại Ayanokouji.\n'
        'Cả lớp lắng nghe.\n'
        'Ayanokouji nghĩ thầm.'
    )
    ch2 = 'Suzune nói chuyện cùng Chabashira.'
    project = Project(tmp_path / 'book', create=True)
    project.edit_chapters([DraftChapter('Chap 1', ch1), DraftChapter('Chap 2', ch2)])

    lines1 = ch1.splitlines(keepends=True)
    pos = 0
    spans1: list[AnalysisSpan] = []
    specs1 = [
        ('character', 'Ayanokouji', 'character', 'Suzune'),
        ('character', 'Ayanokouji', 'character', 'Chabashira'),
        ('character', 'Suzune', 'character', 'Ayanokouji'),
        ('character', 'Ayanokouji', 'group', ''),
        ('character', 'Ayanokouji', 'self', ''),
    ]
    for line, (role, spk, akind, addr) in zip(lines1, specs1, strict=True):
        spans1.append(AnalysisSpan(pos, pos + len(line), role, spk, akind, addr))
        pos += len(line)

    with project.db:
        project.apply_analysis(1, 0, len(ch1), spans1, [], {})
        project.apply_analysis(
            2,
            0,
            len(ch2),
            [AnalysisSpan(0, len(ch2), 'character', 'Suzune', 'character', 'Chabashira')],
            [],
            {},
        )
    chars = {name: cid for cid, name, _ in project.characters()}
    return project, chars


def _mark_audio_current(project: Project, chapter_id: int, version: str) -> None:
    path = project.audio_path(chapter_id, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'mp3')
    with project.db:
        project.db.execute(
            'INSERT OR REPLACE INTO audio(chapter,version,fingerprint,current) VALUES (?,?,?,1)',
            (chapter_id, version, f'fp-{chapter_id}-{version}'),
        )


def test_listener_switch_payload_and_selective_invalidation(tmp_path: Path) -> None:
    project, chars = _setup_dialogue_book(tmp_path)
    try:
        aya = chars['Ayanokouji']
        suz = chars['Suzune']
        cha = chars['Chabashira']

        s1_aya_suz, s1_aya_cha, s1_suz_aya, s1_group, s1_self = project.spans(1, 'vi')
        s2_suz_cha = project.spans(2, 'vi')[0]
        assert s1_aya_suz.addressee_kind == 'character' and s1_aya_suz.addressee_id == suz
        assert not s1_aya_suz.addressee_manual
        assert s1_group.addressee_kind == 'group' and s1_group.addressee_id is None
        assert s1_self.addressee_kind == 'self' and s1_self.addressee_id is None

        with project.db:
            for sid, text in [
                (s1_aya_suz.id, 'Tôi hiểu rồi.'),
                (s1_aya_cha.id, 'Vâng ạ.'),
                (s1_suz_aya.id, 'Cậu nói đúng.'),
                (s1_group.id, 'Mọi người nghe đây.'),
                (s1_self.id, 'Mình phải cẩn thận.'),
                (s2_suz_cha.id, 'Em chào cô.'),
            ]:
                project.db.execute(
                    'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                    (sid, 'vi', text),
                )
            project.replace_reading_pauses(1, 'vi', s1_aya_suz.id, {2: 'longer'})
            project.replace_reading_pauses(1, 'vi', s1_aya_cha.id, {2: 'shorter'})
        project.set_translation(s1_suz_aya.id, 'vi', 'Bản sửa tay.')
        _mark_audio_current(project, 1, 'original')
        _mark_audio_current(project, 1, 'vi')
        _mark_audio_current(project, 2, 'vi')

        # Adding rule Ayanokouji -> Suzune invalidates ONLY unedited Ayanokouji -> Suzune turns.
        r1 = upsert_address_rule(
            project,
            'VI',
            aya,
            'character',
            suz,
            self_term='tôi',
            address_term='cậu',
        )
        assert r1.version == 'vi'
        spans_after = {s.id: s for s in project.spans(1, 'vi')}
        assert spans_after[s1_aya_suz.id].stale is True
        assert spans_after[s1_aya_cha.id].stale is False
        assert spans_after[s1_suz_aya.id].stale is False
        assert spans_after[s1_group.id].stale is False
        assert spans_after[s1_self.id].stale is False
        assert project.spans(2, 'vi')[0].stale is False
        assert project.reading_pauses(1, 'vi') == {(s1_aya_cha.id, 2): 'shorter'}
        assert project.audio_current(1, 'original')
        assert not project.audio_current(1, 'vi')
        assert project.audio_current(2, 'vi')

        upsert_address_rule(project, 'vi', aya, 'character', cha, self_term='em', address_term='cô')
        upsert_address_rule(project, 'vi', aya, 'group', None, self_term='tôi', address_term='các cậu')
        upsert_address_rule(project, 'vi', aya, 'self', None, self_term='mình', address_term='')

        payload = {
            'chapter': 'Chap 1',
            'spans': [
                {'span_id': s1_aya_suz.id, 'character_id': aya, 'speaker': 'Ayanokouji'},
                {'span_id': s1_aya_cha.id, 'character_id': aya, 'addressee_name': 'Cô Chabashira'},
                {'span_id': s1_suz_aya.id, 'character_id': suz},
                {'span_id': s1_group.id, 'character_id': aya},
                {'span_id': s1_self.id, 'character_id': aya},
            ],
        }
        result = apply_address_rules(project, 1, 'vi', payload)
        assert result is payload
        assert result['chapter'] == 'Chap 1'
        p_suz, p_cha, p_back, p_grp, p_slf = payload['spans']
        assert p_suz['addressee_kind'] == 'character'
        assert p_suz['addressee_id'] == suz
        assert p_suz['addressee_name'] == 'Suzune'
        assert p_suz['address_preference'] == {'self_term': 'tôi', 'address_term': 'cậu'}
        assert p_cha['addressee_name'] == 'Cô Chabashira'
        assert p_cha['address_preference'] == {'self_term': 'em', 'address_term': 'cô'}
        assert 'address_preference' not in p_back
        assert p_grp['addressee_kind'] == 'group' and p_grp['addressee_id'] is None
        assert p_grp['address_preference'] == {'self_term': 'tôi', 'address_term': 'các cậu'}
        assert p_slf['addressee_kind'] == 'self' and p_slf['addressee_id'] is None
        assert p_slf['address_preference'] == {'self_term': 'mình'}

        # Listener switch on span 1: Ayanokouji -> Suzune switches to -> Chabashira.
        assert set_listener(project, s1_aya_suz.id, 'character', cha) is True
        switched = project.spans(1, 'vi')[0]
        assert switched.addressee_kind == 'character'
        assert switched.addressee_id == cha
        assert switched.addressee_manual is True

        # Re-applying old analysis preserves manual listener choice.
        with project.db:
            ch1_len = len(project.chapters()[0].text)
            re_spans = [
                AnalysisSpan(s.start, s.end, s.role, 'Ayanokouji' if s.character_id == aya else 'Suzune',
                             'character', 'Suzune' if s.id == s1_aya_suz.id else ('Chabashira' if s.id == s1_aya_cha.id else 'Ayanokouji'))
                if s.addressee_kind == 'character'
                else AnalysisSpan(s.start, s.end, s.role, 'Ayanokouji', s.addressee_kind, '')
                for s in project.spans(1)
            ]
            project.apply_analysis(1, 0, ch1_len, re_spans, [], {})
        assert project.spans(1)[0].addressee_id == cha
        assert project.spans(1)[0].addressee_manual is True

        payload_after = apply_address_rules(
            project,
            1,
            'vi',
            {'spans': [{'span_id': s1_aya_suz.id, 'character_id': aya}]},
        )
        assert payload_after['spans'][0]['addressee_id'] == cha
        assert payload_after['spans'][0]['addressee_name'] == 'Chabashira'
        assert payload_after['spans'][0]['address_preference'] == {'self_term': 'em', 'address_term': 'cô'}
    finally:
        project.close()


def test_scope_precedence_shadowing_and_manual_translation_protection(tmp_path: Path) -> None:
    ch1 = 'A1.\nA2.\nA3.\n'
    ch2 = 'A4.\n'
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('C1', ch1), DraftChapter('C2', ch2)])
        with project.db:
            spans1 = []
            pos = 0
            for line in ch1.splitlines(keepends=True):
                spans1.append(AnalysisSpan(pos, pos + len(line), 'character', 'A', 'character', 'B'))
                pos += len(line)
            project.apply_analysis(1, 0, len(ch1), spans1, [], {})
            project.apply_analysis(2, 0, len(ch2), [AnalysisSpan(0, len(ch2), 'character', 'A', 'character', 'B')], [], {})
        chars = {name: cid for cid, name, _ in project.characters()}
        a, b = chars['A'], chars['B']
        s1, s2, s3 = project.spans(1)
        s4 = project.spans(2)[0]

        with project.db:
            for sid in (s1.id, s2.id, s3.id, s4.id):
                project.db.execute(
                    'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                    (sid, 'vi', f'gen-{sid}'),
                )
        project.set_translation(s3.id, 'vi', 'manual-edit')

        r_def = upsert_address_rule(project, 'vi', a, 'character', b, 'default', self_term='tôi', address_term='cậu')
        with project.db:
            project.db.execute('UPDATE translations SET stale=0')

        # Marker in chapter 2 leaves chapter 1 valid and only invalidates chapter 2.
        r_mark2 = upsert_address_rule(
            project,
            'vi',
            a,
            'character',
            b,
            'from_marker',
            chapter_id=2,
            start_offset=0,
            self_term='anh',
            address_term='em',
        )
        assert [s.stale for s in project.spans(1, 'vi')] == [False, False, False]
        assert project.spans(2, 'vi')[0].stale is True

        with project.db:
            project.db.execute('UPDATE translations SET stale=0')

        # Scene rule over s2..s3 wins over default, leaves s1 and chapter 2 valid, and never marks manual s3 stale.
        r_scene = upsert_address_rule(
            project,
            'vi',
            a,
            'character',
            b,
            'scene',
            chapter_id=1,
            start_offset=s2.start,
            end_offset=s3.end,
            self_term='mình',
            address_term='bạn',
        )
        assert [s.stale for s in project.spans(1, 'vi')] == [False, True, False]
        assert project.spans(1, 'vi')[2].translation == 'manual-edit'
        assert project.spans(2, 'vi')[0].stale is False

        # Narrower scene rule over s2 wins over broader scene rule.
        r_narrow = upsert_address_rule(
            project,
            'vi',
            a,
            'character',
            b,
            'scene',
            chapter_id=1,
            start_offset=s2.start,
            end_offset=s2.end,
            self_term='tao',
            address_term='mày',
        )
        assert resolve_address_rule(project, 'vi', a, 'character', b, 1, s1.start, s1.end) == r_def
        assert resolve_address_rule(project, 'vi', a, 'character', b, 1, s2.start, s2.end) == r_narrow
        assert resolve_address_rule(project, 'vi', a, 'character', b, 1, s3.start, s3.end) == r_scene
        assert resolve_address_rule(project, 'vi', a, 'character', b, 2, s4.start, s4.end) == r_mark2

        # Disapproving narrower rule reverts s2 to r_scene and marks s2 stale, while leaving s1/s3/s4 untouched.
        with project.db:
            project.db.execute('UPDATE translations SET stale=0')
        set_rule_approved(project, r_narrow.id, False)
        assert resolve_address_rule(project, 'vi', a, 'character', b, 1, s2.start, s2.end) == r_scene
        assert [s.stale for s in project.spans(1, 'vi')] == [False, True, False]
        assert project.spans(2, 'vi')[0].stale is False

        # Deleting an already-unapproved rule changes no effective rule, so nothing becomes stale.
        with project.db:
            project.db.execute('UPDATE translations SET stale=0')
        assert delete_address_rule(project, r_narrow.id) is True
        assert [s.stale for s in project.spans(1, 'vi')] == [False, False, False]


@pytest.mark.parametrize('legacy_version', [2, 3, 4])
def test_legacy_migration_to_v5_preserves_progress(tmp_path: Path, legacy_version: int) -> None:
    text = 'Hello.\nWorld.\n'
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('Chap 1', text)])
        with project.db:
            project.apply_analysis(
                1,
                0,
                len(text),
                [
                    AnalysisSpan(0, 7, 'character', 'A'),
                    AnalysisSpan(7, len(text), 'narrator', ''),
                ],
                [],
                {},
            )
            s1, s2 = project.spans(1)
            project.db.execute(
                'INSERT INTO translations(span,language,generated,edited,stale) VALUES (?,?,?,?,0)',
                (s1.id, 'vi', 'Xin chào', 'Chào bạn'),
            )
            project.db.execute(
                'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                (s2.id, 'vi', 'Thế giới.'),
            )
            project.replace_reading_pauses(1, 'vi', s1.id, {1: 'longer'})
            project.db.execute("INSERT INTO chapter_runs VALUES (1,'translate','vi','done')")
        project.set_voice('vi', f'character:{s1.character_id}', 'vieneu:legacy', 'preset', True)
        project.set_voice('vi', 'narrator', 'omnivoice:legacy', 'designed', False)
        _mark_audio_current(project, 1, 'vi')

    # Downgrade schema back to legacy version shape (without addressee columns / address_rules).
    with closing(sqlite3.connect(tmp_path / 'book' / 'project.db')) as db:
        db.execute('PRAGMA foreign_keys = OFF')
        db.executescript(
            'BEGIN;\n' + V8_TO_V6 + f'''
            DROP TABLE address_rules;
            {"DROP TABLE suggestion_rejections;" if legacy_version < 4 else ""}
            {"DROP TABLE scene_results;" if legacy_version < 3 else ""}
            CREATE TABLE spans_old (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter INTEGER NOT NULL REFERENCES chapters(id),
                start INTEGER NOT NULL,
                end INTEGER NOT NULL,
                role TEXT NOT NULL,
                character INTEGER REFERENCES characters(id),
                manual INTEGER NOT NULL DEFAULT 0,
                UNIQUE(chapter,start,end),
                CHECK(start >= 0 AND start < end)
            );
            INSERT INTO spans_old SELECT id,chapter,start,end,role,character,manual FROM spans;
            DROP TABLE spans;
            ALTER TABLE spans_old RENAME TO spans;
            PRAGMA user_version = {legacy_version};
            COMMIT;
            '''
        )

    with Project(tmp_path / 'book') as reopened:
        assert reopened.db.execute('PRAGMA user_version').fetchone()[0] == 12
        spans = reopened.spans(1, 'vi')
        assert all(s.addressee_kind == 'unknown' and s.addressee_id is None and not s.addressee_manual for s in spans)
        assert spans[0].translation == 'Chào bạn'
        assert reopened.reading_pauses(1, 'vi') == {(spans[0].id, 1): 'longer'}
        assert reopened.audio_current(1, 'vi')
        assert reopened.status(1, 'translate', 'vi') == 'done'
        assert list_address_rules(reopened) == []
        assert reopened.voice_assignments('vi', 'vieneu') == {
            f'character:{spans[0].character_id}': ('vieneu:legacy', 'preset', True)}
        assert reopened.voice_assignments('vi', 'omnivoice') == {
            'narrator': ('omnivoice:legacy', 'designed', False)}


def test_merge_characters_conflicts_self_conversion_and_listener_invalidation(tmp_path: Path) -> None:
    text = 'S->T.\nT->S.\nX->S.\nY->T.\n'
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('C1', text)])
        pos = 0
        items = []
        for line, (spk, addr) in zip(
            text.splitlines(keepends=True),
            [('Ayanokouji', 'Ayanokouji Kiyotaka'), ('Ayanokouji Kiyotaka', 'Ayanokouji'),
             ('Suzune', 'Ayanokouji'), ('Kei', 'Ayanokouji Kiyotaka')],
            strict=True,
        ):
            items.append(AnalysisSpan(pos, pos + len(line), 'character', spk, 'character', addr))
            pos += len(line)
        with project.db:
            project.apply_analysis(1, 0, len(text), items, [], {})
        chars = {name: cid for cid, name, _ in project.characters()}
        src, dst = chars['Ayanokouji'], chars['Ayanokouji Kiyotaka']
        suz = chars['Suzune']

        s_st, s_ts, s_xs, s_yt = project.spans(1)
        with project.db:
            for sid in (s_st.id, s_ts.id, s_xs.id, s_yt.id):
                project.db.execute(
                    'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                    (sid, 'vi', f'g-{sid}'),
                )

        # Manual conflicting rules for Suzune -> src vs Suzune -> dst block merge.
        upsert_address_rule(project, 'vi', suz, 'character', src, self_term='tôi', address_term='cậu')
        r_dst = upsert_address_rule(project, 'vi', suz, 'character', dst, self_term='mình', address_term='anh')
        with project.db:
            project.db.execute('UPDATE translations SET stale=0')
        with pytest.raises(ValueError, match='vi'):
            project.merge_characters(src, dst)
        assert project.spans(1)[2].addressee_id == src

        # Resolving with keep_target keeps r_dst and invalidates Suzune -> src (changed pref),
        # while Kei -> dst (unchanged) stays valid!
        project.merge_characters(src, dst, rule_conflict='keep_target')
        after = project.spans(1, 'vi')
        assert after[0].addressee_kind == 'self' and after[0].addressee_id is None
        assert after[1].addressee_kind == 'self' and after[1].addressee_id is None
        assert after[2].addressee_kind == 'character' and after[2].addressee_id == dst
        assert after[2].stale is True
        assert after[3].stale is False
        assert resolve_address_rule(project, 'vi', suz, 'character', dst, 1, 0, 10) == r_dst


def test_scan_seed_drift_review_and_export_import(tmp_path: Path) -> None:
    text = 'A->B.\nA->B.\nA->group.\n'
    with Project(tmp_path / 'src_book', create=True) as project:
        project.edit_chapters([DraftChapter('C1', text)])
        with project.db:
            project.apply_analysis(
                1,
                0,
                len(text),
                [
                    AnalysisSpan(0, 6, 'character', 'Ayanokouji Kiyotaka', 'character', 'Horikita Suzune'),
                    AnalysisSpan(6, 12, 'character', 'Ayanokouji Kiyotaka', 'character', 'Horikita Suzune'),
                    AnalysisSpan(12, len(text), 'character', 'Ayanokouji Kiyotaka', 'group', ''),
                ],
                [],
                {},
            )
        chars = {name: cid for cid, name, _ in project.characters()}
        aya, suz = chars['Ayanokouji Kiyotaka'], chars['Horikita Suzune']
        pairs = scan_listener_pairs(project)
        assert [(p.speaker_id, p.target_kind, p.target_id, p.count) for p in pairs] == [
            (aya, 'character', suz, 2),
            (aya, 'group', None, 1),
        ]
        assert scan_listener_pairs(project, [1], min_count=2) == [pairs[0]]
        assert scan_listener_pairs(project, []) == []
        seeded = seed_default_rules(project, 'vi', [(aya, 'character', suz, 'tôi', 'cậu')])
        assert len(seeded) == 1 and not seeded[0].manual
        # Re-seeding does not overwrite existing rule.
        assert seed_default_rules(project, 'vi', [(aya, 'character', suz, 'anh', 'em')]) == []

        s1, s2, _ = project.spans(1)
        with project.db:
            project.db.execute(
                'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                (s1.id, 'vi', 'Em chào anh.'),
            )
            project.db.execute(
                'INSERT INTO translations(span,language,generated,stale) VALUES (?,?,?,0)',
                (s2.id, 'vi', 'Được thôi.'),  # Missing pronouns is allowed, must NOT be flagged.
            )
        upsert_address_rule(project, 'vi', aya, 'group', None, self_term='tôi', address_term='các cậu')
        upsert_address_rule(project, 'vi', suz, 'character', aya, self_term='em', address_term='anh')

        drift = review_address_drift(project, 'vi')
        assert [(d.span_id, d.reason, d.conflicting_terms, d.manual_translation) for d in drift] == [
            (s1.id, 'term_conflict', ('em', 'anh'), False),
        ]

        exported = export_default_rules(project, 'vi')

    # Target project with ambiguous/missing names tests strict canonical import.
    with Project(tmp_path / 'dst_book', create=True) as dst_project:
        dst_project.edit_chapters([DraftChapter('C1', 'X.\n')])
        with dst_project.db:
            dst_project.apply_analysis(
                1,
                0,
                3,
                [
                    AnalysisSpan(0, 1, 'character', 'Ayanokouji Kiyotaka'),
                    AnalysisSpan(1, 2, 'character', 'Horikita Suzune'),
                    AnalysisSpan(2, 3, 'character', 'Ayanokouji'),
                ],
                [],
                {},
            )
        dst_chars = {name: cid for cid, name, _ in dst_project.characters()}
        # Pre-existing manual rule is preserved when overwrite_manual=False.
        upsert_address_rule(
            dst_project,
            'vi',
            dst_chars['Ayanokouji Kiyotaka'],
            'character',
            dst_chars['Horikita Suzune'],
            self_term='mình',
            address_term='bạn',
            manual=True,
        )
        res = import_default_rules(dst_project, 'vi', exported, overwrite_manual=False)
        assert res.imported == 2  # Group and reverse-direction rules.
        assert ('Ayanokouji Kiyotaka', 'Horikita Suzune', 'existing_manual') in res.skipped
        assert ('Horikita Suzune', 'Ayanokouji Kiyotaka', 'existing_manual') not in res.skipped
        # Ambiguous/missing entries skip cleanly without guessing surname matches.
        res2 = import_default_rules(
            dst_project,
            'vi',
            [{'speaker': 'Ayanokouji Manabu', 'target_kind': 'character', 'target': 'Horikita Suzune', 'self_term': 'anh', 'address_term': 'em'}],
        )
        assert res2.imported == 0
        assert res2.skipped == (('Ayanokouji Manabu', 'Horikita Suzune', 'missing_speaker'),)


def test_address_rules_acquire_script_transaction(tmp_path: Path, monkeypatch) -> None:
    with Project(tmp_path / 'book', create=True) as project:
        project.edit_chapters([DraftChapter('C1', 'Hello.\n')])
        with project.db:
            project.apply_analysis(1, 0, 7, [AnalysisSpan(0, 7, 'character', 'Alice')], [], {})
        alice = project.characters()[0][0]
        calls = 0
        original_tx = project.script_transaction

        def counted_tx():
            nonlocal calls
            calls += 1
            return original_tx()

        monkeypatch.setattr(project, 'script_transaction', counted_tx)
        rule = upsert_address_rule(project, 'vi', alice, 'group', None, self_term='tôi', address_term='các bạn')
        set_rule_approved(project, rule.id, False)
        assert delete_address_rule(project, rule.id) is True
        assert calls == 3
