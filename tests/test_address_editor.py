from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
import pytest

from story_audiobook import address_editor
from story_audiobook.address_editor import (
    AddressEditorDialog,
    chapter_scenes,
    open_address_editor,
)
from story_audiobook.address_rules import (
    list_address_rules,
    resolve_address_rule,
    upsert_address_rule,
)
from story_audiobook.importers import DraftChapter
from story_audiobook.store import AnalysisSpan, Project


def _qt() -> QApplication:
    return QApplication.instance() or QApplication([])


def _char_id(project: Project, name: str) -> int:
    for cid, cname, _ in project.characters():
        if cname == name:
            return cid
    raise AssertionError(f"Character {name!r} not found")


def _build_project(tmp_path: Path, name: str = "vol1") -> Project:
    text = (
        "Ở hành lang trường.\n"
        "\"Cậu đến sớm vậy?\"\n"
        "\"Ừ, tôi có việc cần hỏi.\"\n"
        "***\n"
        "Trong phòng giáo viên.\n"
        "\"Em muốn hỏi gì?\"\n"
        "\"Em xin phép hỏi về kỳ thi.\"\n"
        "\"Cả lớp đều nghe rõ nhé.\"\n"
        "\"Mình phải giữ bình tĩnh.\"\n"
    )
    source = tmp_path / f"{name}.txt"
    source.write_text(text, encoding="utf-8")
    project = Project(tmp_path / name, create=True)
    project.import_book(source, [DraftChapter("Chương 1", text)])
    lines = text.splitlines(keepends=True)
    assert len(lines) == 9
    entries = [
        ("narrator", "", "unknown", ""),
        ("character", "Ayanokouji Kiyotaka", "character", "Horikita Suzune"),
        ("character", "Horikita Suzune", "character", "Ayanokouji Kiyotaka"),
        ("narrator", "", "unknown", ""),
        ("narrator", "", "unknown", ""),
        ("character", "Chabashira Sae", "character", "Ayanokouji Kiyotaka"),
        ("character", "Ayanokouji Kiyotaka", "character", "Chabashira Sae"),
        ("character", "Chabashira Sae", "group", ""),
        ("character", "Ayanokouji Kiyotaka", "self", ""),
    ]
    spans: list[AnalysisSpan] = []
    pos = 0
    for line, (role, speaker, akind, addressee) in zip(lines, entries, strict=True):
        end = pos + len(line)
        spans.append(AnalysisSpan(pos, end, role, speaker, akind, addressee))
        pos = end
    with project.db:
        project.apply_analysis(1, 0, len(text), spans, [], {})
    return project


def test_dialogue_neighbors_listener_edits_and_manual_rules_without_llm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qt()
    warnings: list[str] = []
    monkeypatch.setattr(address_editor, "_warn", lambda _parent, text: warnings.append(text))
    project = _build_project(tmp_path)
    try:
        ayanokouji = _char_id(project, "Ayanokouji Kiyotaka")
        suzune = _char_id(project, "Horikita Suzune")
        chabashira = _char_id(project, "Chabashira Sae")

        all_spans = project.spans(1, "vi")
        with project.db:
            project.save_generated(
                1,
                "vi",
                {
                    all_spans[0].id: "Ở hành lang trường.",
                    all_spans[1].id: "Cậu đến sớm vậy?",
                    all_spans[2].id: "Ừ, tôi có việc cần hỏi.",
                },
            )

        dialog = AddressEditorDialog(project, "vi")
        try:
            assert dialog.turns_table.rowCount() == 6
            dialog.turns_table.setCurrentCell(0, 0)
            neighbors_text = dialog.neighbors_view.toPlainText()
            assert "Ở hành lang trường." in neighbors_text
            assert "Cậu đến sớm vậy?" in neighbors_text
            assert "Ừ, tôi có việc cần hỏi." in neighbors_text
            assert "ĐANG CHỌN" in neighbors_text

            # Guard against selecting speaker as character listener instead of self.
            dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData("character"))
            dialog.listener_char_combo.setCurrentIndex(dialog.listener_char_combo.findData(ayanokouji))
            dialog.save_listener_btn.click()
            assert warnings and "self" in warnings[-1]

            # Correct listener to group, then self, then unknown, then Chabashira.
            for kind, target in (("group", None), ("self", None), ("unknown", None), ("character", chabashira)):
                dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData(kind))
                if target is not None:
                    dialog.listener_char_combo.setCurrentIndex(dialog.listener_char_combo.findData(target))
                dialog.save_listener_btn.click()
                updated = next(s for s in project.spans(1, "vi") if s.id == all_spans[1].id)
                assert updated.addressee_kind == kind
                assert updated.addressee_id == target
                assert updated.addressee_manual is True

            # Restore listener to Suzune, then create manual default, scene, and from_marker rules.
            dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData("character"))
            dialog.listener_char_combo.setCurrentIndex(dialog.listener_char_combo.findData(suzune))
            dialog.save_listener_btn.click()

            dialog.rule_speaker_combo.setCurrentIndex(dialog.rule_speaker_combo.findData(ayanokouji))
            dialog.rule_target_kind_combo.setCurrentIndex(dialog.rule_target_kind_combo.findData("character"))
            dialog.rule_target_char_combo.setCurrentIndex(dialog.rule_target_char_combo.findData(suzune))
            dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("default"))
            dialog.self_term_edit.setText("tôi")
            dialog.address_term_edit.setText("cậu")
            dialog.save_rule_btn.click()

            dialog.rule_target_char_combo.setCurrentIndex(dialog.rule_target_char_combo.findData(chabashira))
            dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("scene"))
            assert dialog.scene_combo.count() == 2
            dialog.scene_combo.setCurrentIndex(1)
            dialog.self_term_edit.setText("em")
            dialog.address_term_edit.setText("cô")
            dialog.save_rule_btn.click()

            # From-marker override starting at turn #7 (Ayanokouji -> Suzune shifts later).
            turn_6 = all_spans[6]
            dialog.rule_speaker_combo.setCurrentIndex(dialog.rule_speaker_combo.findData(ayanokouji))
            dialog.rule_target_kind_combo.setCurrentIndex(dialog.rule_target_kind_combo.findData("character"))
            dialog.rule_target_char_combo.setCurrentIndex(dialog.rule_target_char_combo.findData(suzune))
            dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("from_marker"))
            dialog.rule_start_spin.setValue(turn_6.start)
            dialog.self_term_edit.setText("anh")
            dialog.address_term_edit.setText("em")
            dialog.save_rule_btn.click()

            early = resolve_address_rule(project, "vi", ayanokouji, "character", suzune, 1, all_spans[1].start, all_spans[1].end)
            late = resolve_address_rule(project, "vi", ayanokouji, "character", suzune, 1, turn_6.start, turn_6.end)
            teacher = resolve_address_rule(project, "vi", ayanokouji, "character", chabashira, 1, turn_6.start, turn_6.end)
            assert early is not None and (early.self_term, early.address_term) == ("tôi", "cậu")
            assert late is not None and (late.self_term, late.address_term) == ("anh", "em")
            assert teacher is not None and (teacher.self_term, teacher.address_term) == ("em", "cô")
            assert all(r.manual and r.approved for r in list_address_rules(project, "vi"))
        finally:
            dialog.close()
    finally:
        project.close()


def test_drift_review_preserves_translations_and_ignores_missing_pronouns(tmp_path: Path) -> None:
    _qt()
    project = _build_project(tmp_path)
    try:
        ayanokouji = _char_id(project, "Ayanokouji Kiyotaka")
        suzune = _char_id(project, "Horikita Suzune")
        chabashira = _char_id(project, "Chabashira Sae")

        upsert_address_rule(
            project, "vi", ayanokouji, "character", suzune, "default",
            self_term="tôi", address_term="cậu", manual=True, approved=True,
        )
        upsert_address_rule(
            project, "vi", ayanokouji, "character", chabashira, "default",
            self_term="em", address_term="cô", manual=True, approved=True,
        )
        spans = project.spans(1, "vi")
        omitted_pronoun_span = spans[1]
        conflict_span = spans[6]
        # Turn 1 omits pronouns completely -> must NOT be flagged.
        with project.db:
            project.save_generated(1, "vi", {omitted_pronoun_span.id: "Đến sớm thế?"})
        # Turn 6 manually edited with conflicting pronoun "cậu" instead of "cô" -> flagged, never auto-replaced.
        manual_text = "Cậu cho hỏi về kỳ thi."
        project.set_translation(conflict_span.id, "vi", manual_text)

        dialog = AddressEditorDialog(project, "vi")
        try:
            assert dialog.drift_table.rowCount() == 1
            assert len(dialog._drift_items) == 1
            drift = dialog._drift_items[0]
            assert drift.span_id == conflict_span.id
            assert drift.manual_translation is True
            assert "cậu" in drift.conflicting_terms

            # Verify existing translations were never overwritten automatically.
            refreshed = {s.id: s for s in project.spans(1, "vi")}
            assert refreshed[omitted_pronoun_span.id].translation == "Đến sớm thế?"
            assert refreshed[conflict_span.id].translation == manual_text

            # Confirm drift keeps text intact; jumping moves back to turn view.
            dialog.tabs.setCurrentIndex(1)
            dialog.drift_confirm_btn.click()
            refreshed_after = {s.id: s for s in project.spans(1, "vi")}
            assert refreshed_after[conflict_span.id].translation == manual_text
            dialog.drift_rule_btn.click()
            assert dialog.tabs.currentIndex() == 0
            assert dialog.rule_editor_btn.isChecked()
            assert dialog.rule_scope_combo.currentData() == "from_marker"
            assert dialog.rule_start_spin.value() == conflict_span.start
            dialog.tabs.setCurrentIndex(1)
            dialog.drift_jump_btn.click()
            assert dialog.tabs.currentIndex() == 0
            assert dialog._current_span() is not None and dialog._current_span().id == conflict_span.id
        finally:
            dialog.close()
    finally:
        project.close()


def test_cross_volume_export_import_requires_exact_canonical_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qt()
    infos: list[str] = []
    monkeypatch.setattr(address_editor, "_info", lambda _parent, text: infos.append(text))

    vol1 = _build_project(tmp_path, "vol1")
    text2 = (
        "\"Xin chào.\"\n"
        "\"Chào.\"\n"
        "\"Tôi là Sakura Airi.\"\n"
        "\"Còn tôi là Sakura Ichika.\"\n"
    )
    src2 = tmp_path / "vol2.txt"
    src2.write_text(text2, encoding="utf-8")
    vol2 = Project(tmp_path / "vol2", create=True)
    vol2.import_book(src2, [DraftChapter("Chương 1", text2)])
    lines2 = text2.splitlines(keepends=True)
    vol2_entries = [
        ("character", "Ayanokouji Kiyotaka", "character", "Horikita Suzune"),
        ("character", "Horikita Suzune", "character", "Ayanokouji Kiyotaka"),
        ("character", "Sakura Airi", "unknown", ""),
        ("character", "Sakura Ichika", "unknown", ""),
    ]
    pos = 0
    vol2_spans: list[AnalysisSpan] = []
    for line, (role, spk, akind, addr) in zip(lines2, vol2_entries, strict=True):
        end = pos + len(line)
        vol2_spans.append(AnalysisSpan(pos, end, role, spk, akind, addr))
        pos = end
    with vol2.db:
        vol2.apply_analysis(1, 0, len(text2), vol2_spans, [], {})

    try:
        aya1 = _char_id(vol1, "Ayanokouji Kiyotaka")
        suz1 = _char_id(vol1, "Horikita Suzune")
        chab1 = _char_id(vol1, "Chabashira Sae")
        # Add an unapproved rule and a surname-only rule that must NOT export/match unsafely.
        upsert_address_rule(vol1, "vi", aya1, "character", suz1, "default", self_term="tôi", address_term="cậu", approved=True)
        upsert_address_rule(vol1, "vi", aya1, "character", chab1, "default", self_term="em", address_term="cô", approved=False)
        with vol1.db:
            vol1.db.execute("INSERT INTO characters(name) VALUES ('Sakura')")
        sakura_short = _char_id(vol1, "Sakura")
        upsert_address_rule(vol1, "vi", aya1, "character", sakura_short, "default", self_term="tôi", address_term="bạn", approved=True)

        export_path = tmp_path / "defaults.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args, **kwargs: (str(export_path), "JSON (*.json)"))
        dlg1 = AddressEditorDialog(vol1, "vi")
        try:
            assert not dlg1.overwrite_import_action.isChecked()
            assert dlg1.export_defaults_action in dlg1.rules_menu.actions()
            assert dlg1.import_defaults_action in dlg1.rules_menu.actions()
            assert dlg1.overwrite_import_action in dlg1.rules_menu.actions()
            dlg1.export_defaults_action.trigger()
        finally:
            dlg1.close()

        exported = json.loads(export_path.read_text(encoding="utf-8"))
        assert len(exported["rules"]) == 2  # unapproved Chabashira rule excluded

        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args, **kwargs: (str(export_path), "JSON (*.json)"))
        dlg2 = AddressEditorDialog(vol2, "vi")
        try:
            dlg2.import_defaults_action.trigger()
            aya2 = _char_id(vol2, "Ayanokouji Kiyotaka")
            suz2 = _char_id(vol2, "Horikita Suzune")
            upsert_address_rule(
                vol2, "vi", aya2, "character", suz2, "default",
                self_term="mình", address_term="bạn", manual=True, approved=True,
            )
            dlg2.import_defaults_action.trigger()
            protected = resolve_address_rule(vol2, "vi", aya2, "character", suz2, 1, 0, 10)
            assert protected is not None and protected.self_term == "mình"
            dlg2.overwrite_import_action.trigger()
            assert dlg2.overwrite_import_action.isChecked()
            dlg2.import_defaults_action.trigger()
        finally:
            dlg2.close()

        aya2 = _char_id(vol2, "Ayanokouji Kiyotaka")
        suz2 = _char_id(vol2, "Horikita Suzune")
        imported_rule = resolve_address_rule(vol2, "vi", aya2, "character", suz2, 1, 0, 10)
        assert imported_rule is not None
        assert (imported_rule.self_term, imported_rule.address_term) == ("tôi", "cậu")
        # Shared surname "Sakura" must NOT map to "Sakura Airi" or "Sakura Ichika".
        assert len(list_address_rules(vol2, "vi")) == 1
        assert infos and "Bỏ qua 1 mục" in infos[-1]
    finally:
        vol1.close()
        vol2.close()


def test_open_address_editor_callable_and_scene_splitting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _qt()
    project = _build_project(tmp_path)
    try:
        assert len(chapter_scenes(project.chapters()[0].text)) == 2

        monkeypatch.setattr(AddressEditorDialog, "exec", lambda self: int(QDialog.DialogCode.Accepted))
        assert open_address_editor(project, "vi") is True

        monkeypatch.setattr(AddressEditorDialog, "exec", lambda self: int(QDialog.DialogCode.Rejected))
        assert open_address_editor(project, "vi") is False
    finally:
        project.close()


def test_workspace_search_navigation_and_position_preservation(tmp_path: Path) -> None:
    _qt()
    project = _build_project(tmp_path)
    try:
        ayanokouji = _char_id(project, "Ayanokouji Kiyotaka")
        suzune = _char_id(project, "Horikita Suzune")
        chabashira = _char_id(project, "Chabashira Sae")
        upsert_address_rule(
            project, "vi", ayanokouji, "character", suzune, "default",
            self_term="tôi", address_term="cậu", manual=True, approved=True,
        )
        upsert_address_rule(
            project, "vi", ayanokouji, "character", chabashira, "default",
            self_term="em", address_term="cô", manual=True, approved=False,
        )
        spans = project.spans(1, "vi")
        target_span = spans[6]  # Ayanokouji -> Chabashira
        with project.db:
            project.save_generated(1, "vi", {spans[1].id: "Cậu đến sớm vậy?", target_span.id: "Thưa cô."})

        dialog = AddressEditorDialog(project, "vi")
        try:
            assert dialog.width() <= 1280 and dialog.height() <= 720
            # Initial selection is inferred; position label tracks visible rows.
            assert "Suy luận" in dialog.listener_state_lbl.text()
            assert dialog.turn_position_lbl.text() == "1 / 6"
            dialog.next_turn_btn.click()
            assert dialog.turn_position_lbl.text() == "2 / 6"
            dialog.prev_turn_btn.click()
            assert dialog.turn_position_lbl.text() == "1 / 6"

            # Search filters rows via hidden state; _current_span() must target the visible match.
            dialog.turns_search_edit.setText("kỳ thi")
            cur = dialog._current_span()
            assert cur is not None and cur.id == target_span.id
            assert dialog.turn_position_lbl.text() == "1 / 1"

            # Saving listener, translation, and confirming preserves selection and flips explicit state.
            dialog.save_listener_btn.click()
            assert dialog._current_span() is not None and dialog._current_span().id == target_span.id
            assert "thủ công" in dialog.listener_state_lbl.text().casefold()

            dialog.translation_edit.setPlainText("Em có việc muốn hỏi cô.")
            dialog.save_translation_btn.click()
            assert dialog._current_span() is not None and dialog._current_span().id == target_span.id
            dialog.confirm_translation_btn.click()
            assert dialog._current_span() is not None and dialog._current_span().id == target_span.id

            # Rules directory filter isolates pending vs approved rules and targets visible rule.
            dialog.tabs.setCurrentIndex(2)
            dialog.rules_filter_combo.setCurrentIndex(dialog.rules_filter_combo.findData("pending"))
            selected = dialog._selected_rule()
            assert selected is not None and not selected.approved
        finally:
            dialog.close()
    finally:
        project.close()


def test_contextual_rule_editor_preserves_scope_and_listener_values(tmp_path: Path) -> None:
    qt = _qt()
    project = _build_project(tmp_path)
    dialog = AddressEditorDialog(project, "vi")
    dialog.show()
    try:
        assert not dialog.self_term_edit.isVisible()
        dialog.rule_editor_btn.click()
        assert dialog.self_term_edit.isVisible()
        dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData("group"))
        assert not dialog.listener_char_combo.isVisible()
        dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData("character"))
        assert dialog.listener_char_combo.isVisible()

        dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("scene"))
        qt.processEvents()
        assert dialog.scene_combo.isVisible()
        assert dialog.rule_start_spin.isVisible() and dialog.rule_end_spin.isVisible()
        bounds = (dialog.rule_start_spin.value(), dialog.rule_end_spin.value())
        dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("default"))
        assert not dialog.scene_combo.isVisible() and not dialog.rule_start_spin.isVisible()
        assert (dialog.rule_start_spin.value(), dialog.rule_end_spin.value()) == bounds
        dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("from_marker"))
        assert dialog.rule_start_spin.isVisible() and not dialog.scene_combo.isVisible()
        assert dialog.rule_start_spin.isEnabled() and not dialog.rule_end_spin.isEnabled()

        dialog.rule_target_kind_combo.setCurrentIndex(dialog.rule_target_kind_combo.findData("group"))
        assert not dialog.rule_target_char_combo.isVisible()
    finally:
        dialog.close()
        project.close()


@pytest.mark.parametrize("size", [(960, 600), (1380, 860)])
def test_inspector_saves_stay_visible_while_fields_scroll(tmp_path: Path, size: tuple[int, int]) -> None:
    qt = _qt()
    project = _build_project(tmp_path)
    dialog = AddressEditorDialog(project, "vi")
    dialog.resize(*size)
    dialog.show()
    try:
        dialog.rule_editor_btn.click()
        dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("scene"))
        dialog.rule_note_edit.setText("Ghi chú dài " * 80)
        qt.processEvents()
        scroll = dialog.inspector_scroll
        assert scroll.verticalScrollBar().maximum() > 0
        footer = dialog.inspector_footer
        buttons = (dialog.save_listener_btn, dialog.save_rule_btn, dialog.save_translation_btn,
                   dialog.confirm_translation_btn)
        for position in (0, scroll.verticalScrollBar().maximum()):
            scroll.verticalScrollBar().setValue(position)
            qt.processEvents()
            for button in buttons:
                assert button.isVisible()
                assert footer.isAncestorOf(button)
                assert dialog.rect().contains(button.mapTo(dialog, button.rect().topLeft()))
                assert dialog.rect().contains(button.mapTo(dialog, button.rect().bottomRight()))
                assert button.width() >= button.sizeHint().width()
        assert dialog.width() == size[0] and dialog.height() == size[1]

        dialog.listener_kind_combo.setCurrentIndex(dialog.listener_kind_combo.findData("group"))
        dialog.save_listener_btn.click()
        span = dialog._current_span()
        assert span is not None
        assert next(s for s in project.spans(1, "vi") if s.id == span.id).addressee_kind == "group"
        dialog.self_term_edit.setText("tôi")
        dialog.address_term_edit.setText("các bạn")
        dialog.save_rule_btn.click()
        assert any(rule.address_term == "các bạn" for rule in list_address_rules(project, "vi"))
        dialog.translation_edit.setPlainText("Các bạn nghe tôi nhé.")
        dialog.save_translation_btn.click()
        assert next(s for s in project.spans(1, "vi") if s.id == span.id).translation == "Các bạn nghe tôi nhé."
    finally:
        dialog.close()
        project.close()


def test_empty_rules_and_drift_offer_working_next_steps(tmp_path: Path) -> None:
    qt = _qt()
    project = _build_project(tmp_path)
    dialog = AddressEditorDialog(project, "vi")
    dialog.show()
    try:
        dialog.tabs.setCurrentIndex(1)
        qt.processEvents()
        assert "Tiếp tục" in dialog.drift_context_view.toPlainText()
        assert dialog.drift_continue_btn.isVisible()
        dialog.drift_continue_btn.click()
        assert dialog.tabs.currentIndex() == 0
        dialog.tabs.setCurrentIndex(2)
        assert "Tạo quy tắc" in dialog.rule_detail_lbl.text()
        dialog.new_rule_btn.click()
        qt.processEvents()
        assert dialog.tabs.currentIndex() == 0
        assert dialog.rule_editor_btn.isChecked()
        assert dialog.self_term_edit.isVisible() and dialog.save_rule_btn.isVisible()
    finally:
        dialog.close()
        project.close()


def test_prefill_syncs_scope_editing_rule_replaces_old_and_pending_rule_notice(tmp_path: Path) -> None:
    qt = _qt()
    project = _build_project(tmp_path)
    ayanokouji = _char_id(project, "Ayanokouji Kiyotaka")
    suzune = _char_id(project, "Horikita Suzune")
    chabashira = _char_id(project, "Chabashira Sae")
    all_spans = project.spans(1, "vi")

    # Seed a pending rule for turn 1 and a scene rule for turn 6 so both behaviors are exercised on open.
    upsert_address_rule(
        project, "vi", ayanokouji, "character", suzune, "default",
        self_term="tớ", address_term="cậu", manual=False, approved=False,
    )
    scene_rule = upsert_address_rule(
        project, "vi", chabashira, "character", ayanokouji, "scene",
        chapter_id=1, start_offset=all_spans[5].start, end_offset=all_spans[8].end,
        self_term="cô", address_term="em", manual=True, approved=True,
    )
    dialog = AddressEditorDialog(project, "vi")
    dialog.show()
    try:
        # Pending rule notice is visible immediately on initial open (_refresh_rules ran before _refresh_turns).
        assert "quy tắc chờ duyệt" in dialog.resolved_rule_lbl.text()

        # Selecting a turn covered by a scene rule syncs rule_scope_combo to 'scene',
        # then selecting a turn without an active rule resets scope back to 'default'.
        dialog.rule_editor_btn.setChecked(True)
        dialog._select_span(1, all_spans[5].id)
        assert dialog.rule_scope_combo.currentData() == "scene"
        assert dialog.self_term_edit.text() == "cô"
        dialog._select_span(1, all_spans[6].id)
        assert dialog.rule_scope_combo.currentData() == "default"
        assert dialog.self_term_edit.text() == ""

        # Loading a rule from the Rules tab and changing its scope replaces the old rule instead of duplicating it.
        dialog.tabs.setCurrentIndex(2)
        rule_row = next(i for i, r in enumerate(dialog._visible_rules) if r.id == scene_rule.id)
        dialog.rules_table.setCurrentCell(rule_row, 0)
        dialog.load_rule_btn.click()
        assert dialog._editing_rule_id == scene_rule.id
        dialog.rule_scope_combo.setCurrentIndex(dialog.rule_scope_combo.findData("default"))
        dialog.save_rule_btn.click()
        qt.processEvents()
        remaining = [r for r in list_address_rules(project, "vi") if r.speaker_id == chabashira]
        assert len(remaining) == 1 and remaining[0].scope == "default" and remaining[0].id != scene_rule.id
    finally:
        dialog.close()
        project.close()
