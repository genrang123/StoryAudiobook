import assert from "node:assert/strict";
import { withBrowserSession } from "./cdp_harness.mjs";

const cfg = JSON.parse(process.argv[2] || "{}");
assert.ok(cfg.url, "Expected base URL");
assert.ok(cfg.chromeBin, "Expected Chrome/Edge binary");

async function main() {
  await withBrowserSession(
    {
      chromeBin: cfg.chromeBin,
      viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
      sessionLabel: "multilingual-workflow",
    },
    async (session) => {
      await session.navigate(cfg.url);
    // 1) Wait for initial load with unconfirmed source language on en edition
    await session.waitFor(`(() => { const b = document.getElementById("edition-bar"); return Boolean(b && !b.hidden && document.querySelector("#reader-cards .reader-card")); })()`);
    const initial = await session.evalJs(`(() => {
      const bar = document.getElementById("edition-bar");
      const srcRow = document.getElementById("edition-source-bar");
      const primaryBtn = document.getElementById("primary-action-btn");
      return {
        langVal: document.getElementById("edition-language-select")?.value || "",
        purposeVal: document.getElementById("edition-purpose-select")?.value || "",
        sourceUnconfirmed: srcRow?.classList.contains("is-unconfirmed") || false,
        sourceStatus: document.getElementById("edition-source-status")?.textContent.trim() || "",
        primaryDisabled: Boolean(primaryBtn?.disabled || primaryBtn?.hasAttribute("disabled")),
        textareasAtRest: document.querySelectorAll("#reader-cards textarea").length,
        barVisible: Boolean(bar && !bar.hidden),
      };
    })()`);
    assert.equal(initial.barVisible, true);
    assert.equal(initial.langVal, "en");
    assert.equal(initial.purposeVal, "personal");
    assert.equal(initial.sourceUnconfirmed, true, "Unconfirmed source volume must show warning row");
    assert.equal(initial.primaryDisabled, true, "Primary run button must stay disabled until source language is confirmed");
    assert.equal(initial.textareasAtRest, 0, "Reader cards must have 0 textareas at rest");

    // 2) Confirm source language using 'other' -> real BCP47 code 'en-GB' (never persists 'other')
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-source-select");
      sel.value = "other";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    const customShown = await session.evalJs(`(() => {
      const inp = document.getElementById("edition-source-custom-input");
      const btn = document.getElementById("edition-source-confirm-btn");
      return { inputHidden: Boolean(inp?.hidden), confirmDisabledEmpty: Boolean(btn?.disabled) };
    })()`);
    assert.equal(customShown.inputHidden, false, "Selecting 'other' must reveal BCP47 input");
    assert.equal(customShown.confirmDisabledEmpty, true, "Confirm must remain disabled until valid BCP47 code is entered");

    // Typing literal 'other' stays invalid; typing 'en-GB' enables confirmation
    await session.evalJs(`(() => {
      const inp = document.getElementById("edition-source-custom-input");
      inp.value = "other";
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    assert.equal(
      await session.evalJs(`Boolean(document.getElementById("edition-source-confirm-btn")?.disabled)`),
      true,
      "Literal 'other' must never be accepted as a BCP47 code",
    );

    await session.evalJs(`(() => {
      const inp = document.getElementById("edition-source-custom-input");
      inp.value = "en-GB";
      inp.dispatchEvent(new Event("input", { bubbles: true }));
      document.getElementById("edition-source-confirm-btn").click();
    })()`);

    await session.waitFor(`document.getElementById("edition-source-bar")?.classList.contains("is-confirmed")`);
    const afterConfirm = await session.evalJs(`(() => ({
      modeText: document.getElementById("edition-mode-badge")?.textContent.trim() || "",
      sourceStatus: document.getElementById("edition-source-status")?.textContent.trim() || "",
      sourceControlsHidden: Boolean(document.getElementById("edition-source-controls")?.hidden),
      sourceToggleHidden: Boolean(document.getElementById("edition-source-edit-toggle")?.hidden),
      mergedHref: document.getElementById("download-merged-link")?.getAttribute("href") || "",
      mergedText: document.getElementById("download-merged-link")?.textContent.trim() || "",
      cardText0: document.querySelector('#reader-cards .reader-card[data-span-id="101"] .reader-card-text')?.textContent.trim() || "",
    }))()`);
    assert.equal(afterConfirm.modeText, "Đọc nguyên tác", "en-GB source with en edition must enter Read Original mode");
    assert.ok(afterConfirm.sourceStatus.includes("en-GB"), `Expected en-GB in source status: ${afterConfirm.sourceStatus}`);
    assert.equal(afterConfirm.sourceControlsHidden, true, "Confirmed source controls should collapse behind Đổi disclosure");
    assert.equal(afterConfirm.sourceToggleHidden, false, "Confirmed source must expose concise Đổi toggle");
    assert.ok(afterConfirm.mergedHref.includes("language=en"), `Expected en-qualified merged URL: ${afterConfirm.mergedHref}`);
    assert.ok(afterConfirm.mergedText.includes("Tiếng Anh (Mỹ)"), `Expected per-language download label: ${afterConfirm.mergedText}`);
    assert.ok(afterConfirm.cardText0.includes("colour"), "Original mode must preserve UK English spelling");

    // Verify clicking Đổi reveals source controls and Đóng collapses them again
    await session.evalJs(`document.getElementById("edition-source-edit-toggle").click()`);
    await session.waitFor(`!document.getElementById("edition-source-controls")?.hidden`);
    await session.evalJs(`document.getElementById("edition-source-edit-toggle").click()`);
    await session.waitFor(`Boolean(document.getElementById("edition-source-controls")?.hidden)`);

    // 3) Switch edition language to 'zh' (zero AI calls) and verify zh qualified download + reader + compact personal state
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-language-select");
      sel.value = "zh";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-language-select")?.value === "zh" && document.querySelector('#reader-cards .reader-card[data-span-id="101"] .reader-card-text')?.textContent.includes("你好")`);
    const zhState = await session.evalJs(`(() => ({
      modeText: document.getElementById("edition-mode-badge")?.textContent.trim() || "",
      mergedHref: document.getElementById("download-merged-link")?.getAttribute("href") || "",
      mergedText: document.getElementById("download-merged-link")?.textContent.trim() || "",
      rightsHidden: Boolean(document.getElementById("edition-rights-pill")?.hidden),
      rightsState: document.getElementById("edition-rights-pill")?.dataset.rightsState || "",
      zhEngineOpts: Array.from(document.getElementById("edition-tts-engine-select")?.options || []).map((o) => o.value),
    }))()`);
    assert.ok(zhState.modeText.includes("Quan thoại"), `Expected translate mode for zh: ${zhState.modeText}`);
    assert.ok(zhState.mergedHref.includes("language=zh"), `Expected zh-qualified merged URL: ${zhState.mergedHref}`);
    assert.ok(zhState.mergedText.includes("Quan thoại"), `Expected zh download label: ${zhState.mergedText}`);
    assert.equal(zhState.rightsHidden, true, "Personal mode must hide redundant Cá nhân pill next to Nghe cá nhân selector");
    assert.equal(zhState.rightsState, "personal");
    assert.equal(zhState.zhEngineOpts.includes("supertonic"), false, "Supertonic 3 must NOT be listed for Mandarin");

    // 3b) Test per-edition engine override in sidebar Voices area (espeak -> back to auto)
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-tts-engine-select");
      sel.value = "espeak";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-tts-engine-select")?.value === "espeak" && !document.getElementById("edition-tts-engine-select")?.disabled`);
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-tts-engine-select");
      sel.value = "auto";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-tts-engine-select")?.value === "auto" && !document.getElementById("edition-tts-engine-select")?.disabled`);

    // 4) Switch zh edition purpose to 'commercial' and verify clear unverified rights warning
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-purpose-select");
      sel.value = "commercial";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-rights-pill")?.dataset.rightsState === "unverified"`);
    const commercialState = await session.evalJs(`(() => ({
      rightsPill: document.getElementById("edition-rights-pill")?.textContent.trim() || "",
      rightsNoteHidden: Boolean(document.getElementById("edition-rights-note")?.hidden),
      rightsNoteText: document.getElementById("edition-rights-note")?.textContent.trim() || "",
    }))()`);
    assert.equal(commercialState.rightsPill, "Chưa xác minh quyền bán");
    assert.equal(commercialState.rightsNoteHidden, false);
    assert.ok(commercialState.rightsNoteText.length > 0);

    // 5) Edit individual sentence in Reader, preview ACTUAL edited text, then save -> Previous Export + Needs Rebuild
    await session.evalJs(`(() => {
      const btn = document.querySelector('#reader-cards .reader-card[data-span-id="101"] [data-reader-sentence-action="edit"]');
      btn.click();
    })()`);
    await session.waitFor(`Boolean(document.querySelector('#reader-cards .reader-edit-textarea'))`);
    await session.evalJs(`(() => {
      const ta = document.querySelector('#reader-cards .reader-edit-textarea');
      ta.value = "你好，修订版。";
      ta.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('#reader-cards [data-reader-sentence-action="preview"]').click();
    })()`);
    await session.waitFor(`Boolean(document.querySelector('audio.reader-preview-audio')?.getAttribute("src"))`);
    const previewAudioSrc = await session.evalJs(`document.querySelector('audio.reader-preview-audio')?.getAttribute("src") || ""`);
    assert.ok(previewAudioSrc.includes("/api/projects/ml-demo/"), `Expected local preview audio URL, got: ${previewAudioSrc}`);

    await session.evalJs(`document.querySelector('#reader-cards [data-reader-sentence-action="save"]').click()`);
    await session.waitFor(`!document.querySelector('#reader-cards .reader-edit-textarea') && document.querySelector('#reader-cards .reader-card[data-span-id="101"] .reader-card-text')?.textContent.includes("修订版")`);
    await session.waitFor(`(() => { const el = document.getElementById("output-previous-export"); return Boolean(el && !el.hidden); })()`);

    const afterEdit = await session.evalJs(`(() => ({
      editedChip: document.querySelector('#reader-cards .reader-card[data-span-id="101"] .reader-status-chip.is-edited')?.textContent.trim() || "",
      rebuildPillHidden: Boolean(document.getElementById("edition-rebuild-pill")?.hidden),
      prevBadge: document.getElementById("previous-export-badge")?.textContent.trim() || "",
      prevRebuildHidden: Boolean(document.getElementById("previous-export-rebuild-note")?.hidden),
      prevDownloadHidden: Boolean(document.getElementById("download-previous-export-link")?.hidden),
      prevCaption: document.getElementById("previous-export-caption")?.textContent.trim() || "",
      chapterMeta: document.querySelector('#chapter-list .chapter-item[data-chapter-id="1"] .chapter-item-meta')?.textContent.trim() || "",
    }))()`);
    assert.equal(afterEdit.editedChip, "Đã sửa tay");
    assert.equal(afterEdit.rebuildPillHidden, false, "Edition bar must show Cần tạo lại");
    assert.ok(afterEdit.prevBadge.includes("Bản xuất trước"), `Expected Bản xuất trước badge: ${afterEdit.prevBadge}`);
    assert.equal(afterEdit.prevRebuildHidden, false, "Previous export box must show Cần tạo lại");
    assert.equal(afterEdit.prevDownloadHidden, true, "Unverified previous export download must be hidden in commercial mode");
    assert.ok(afterEdit.prevCaption.includes("thương mại"), `Expected commercial warning on unverified previous export: ${afterEdit.prevCaption}`);
    assert.ok(afterEdit.chapterMeta.includes("Cần tạo lại"), `Expected chapter meta rebuild tag: ${afterEdit.chapterMeta}`);

    // Play previous export -> player dock badge shows Bản xuất trước
    await session.evalJs(`document.getElementById("play-previous-export-btn").click()`);
    await session.waitFor(`(() => { const d = document.getElementById("listening-dock"); const b = document.getElementById("player-track-badge"); return Boolean(d && !d.hidden && b && b.textContent.includes("Bản xuất trước")); })()`);

    // 6) Switch to Phase 2 (translate) and resolve stale manual edit (Cần xem lại -> Giữ bản sửa)
    await session.evalJs(`(() => {
      const tabs = document.getElementById("phase-strip");
      tabs.selected = 1;
      tabs.dispatchEvent(new CustomEvent("change", { detail: { index: 1, value: "translate" } }));
    })()`);
    await session.waitFor(`Boolean(document.querySelector('#phase-translation-view .pt-row[data-span-id="102"] .pt-review-box'))`);
    const reviewBefore = await session.evalJs(`(() => {
      const row = document.querySelector('#phase-translation-view .pt-row[data-span-id="102"]');
      return {
        reviewChip: row.querySelector(".pt-status-chip.is-review")?.textContent.trim() || "",
        candidateText: row.querySelector(".pt-review-candidate")?.textContent.trim() || "",
      };
    })()`);
    assert.equal(reviewBefore.reviewChip, "Cần xem lại");
    assert.ok(reviewBefore.candidateText.includes("新译文"), `Expected candidate text in review box: ${reviewBefore.candidateText}`);

    await session.evalJs(`document.querySelector('#phase-translation-view .pt-row[data-span-id="102"] [data-pt-sentence-action="keep"]').click()`);
    await session.waitFor(`!document.querySelector('#phase-translation-view .pt-row[data-span-id="102"] .pt-review-box')`);

    // 7) Switch to Phase 3 (assign_voices): single eligible commercial voice + overwrite confirmation
    await session.evalJs(`(() => {
      const tabs = document.getElementById("phase-strip");
      tabs.selected = 2;
      tabs.dispatchEvent(new CustomEvent("change", { detail: { index: 2, value: "assign_voices" } }));
    })()`);
    await session.waitFor(`Boolean(document.querySelector('#phase-voices-view .pv-single-voice-box:not([hidden])'))`);
    const singleVoiceOpts = await session.evalJs(`Array.from(document.querySelectorAll('#phase-voices-view .pv-single-voice-select option')).map(o => ({ value: o.value, text: o.textContent }))`);
    assert.deepEqual(
      singleVoiceOpts.map((o) => o.value),
      ["vetted-commercial-zh-1"],
      `Commercial mode must only expose verified commercial voice: ${JSON.stringify(singleVoiceOpts)}`,
    );

    // Clicking Apply must open overwrite confirmation modal first (not directly mutate!)
    await session.evalJs(`document.querySelector('#phase-voices-view [data-pv-single-action="apply"]').click()`);
    await session.waitFor(`Boolean(document.getElementById("single-voice-dialog")?.open)`);
    const singleDialogInfo = await session.evalJs(`(() => ({
      desc: document.getElementById("single-voice-desc")?.textContent.trim() || "",
      targetName: document.getElementById("single-voice-target-name")?.textContent.trim() || "",
    }))()`);
    assert.ok(singleDialogInfo.desc.includes("2"), `Expected overwrite role count in dialog: ${singleDialogInfo.desc}`);
    assert.ok(singleDialogInfo.targetName.includes("Vetted Commercial ZH"));

    await session.evalJs(`document.getElementById("single-voice-confirm-btn").click()`);
    await session.waitFor(`!document.getElementById("single-voice-dialog")?.open && document.getElementById("edition-rights-pill")?.dataset.rightsState === "verified"`);

    // 8) Trigger primary run -> Consent dialog displays active edition -> confirm -> /consent & /run receive language=zh
    await session.evalJs(`document.getElementById("primary-action-btn").click()`);
    await session.waitFor(`Boolean(document.getElementById("consent-dialog")?.open)`);
    const consentEditionText = await session.evalJs(`document.getElementById("consent-edition")?.textContent.trim() || ""`);
    assert.ok(consentEditionText.includes("Quan thoại"), `Expected active edition in consent dialog: ${consentEditionText}`);
    await session.evalJs(`document.getElementById("consent-confirm-btn").click()`);
    await session.waitFor(`!document.getElementById("consent-dialog")?.open`);
    // Wait briefly for /run POST to finish
    await new Promise((r) => setTimeout(r, 250));

    // 9) Switch back to 'en' edition -> verify Supertonic 3 commercial OpenRAIL (e) disclosure + en MP3 intact & 0 en AI calls
    await session.evalJs(`(() => {
      const sel = document.getElementById("edition-language-select");
      sel.value = "en";
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-language-select")?.value === "en" && document.getElementById("download-merged-link")?.getAttribute("href")?.includes("language=en")`);

    await session.evalJs(`(() => {
      const engSel = document.getElementById("edition-tts-engine-select");
      engSel.value = "supertonic";
      engSel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-tts-engine-select")?.value === "supertonic" && !document.getElementById("edition-tts-engine-select")?.disabled`);
    await session.evalJs(`(() => {
      const purpSel = document.getElementById("edition-purpose-select");
      purpSel.value = "commercial";
      purpSel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-rights-pill")?.dataset.rightsState === "verified" && !document.getElementById("edition-rights-note")?.hidden`);
    const supertonicCommercial = await session.evalJs(`(() => ({
      noteText: document.getElementById("edition-rights-note")?.textContent.trim() || "",
      licenseHref: document.querySelector("#edition-rights-note a.inline-license-link")?.getAttribute("href") || "",
    }))()`);
    assert.ok(supertonicCommercial.noteText.includes("Supertonic 3") && supertonicCommercial.noteText.includes("OpenRAIL"), `Expected Supertonic 3 OpenRAIL disclosure: ${supertonicCommercial.noteText}`);
    assert.ok(supertonicCommercial.licenseHref.includes("Supertone/supertonic-3"), `Expected official Supertonic 3 license link: ${supertonicCommercial.licenseHref}`);

    // Restore en purpose to personal before phone layout & EN locale check
    await session.evalJs(`(() => {
      const purpSel = document.getElementById("edition-purpose-select");
      purpSel.value = "personal";
      purpSel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await session.waitFor(`document.getElementById("edition-rights-pill")?.hidden === true`);

    // 10) Responsive compact phone header check (390x844) + EN UI locale switch
    await session.setViewport({ width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    await new Promise((r) => setTimeout(r, 120));
    const phoneMetrics = await session.evalJs(`(() => ({
      overflow: document.documentElement.scrollWidth - window.innerWidth,
      barHeight: document.getElementById("edition-bar")?.getBoundingClientRect().height || 0,
      sourceControlsHidden: Boolean(document.getElementById("edition-source-controls")?.hidden),
      rightsPillHidden: Boolean(document.getElementById("edition-rights-pill")?.hidden),
    }))()`);
    assert.ok(phoneMetrics.overflow <= 1, `Phone viewport must have zero horizontal overflow, got ${phoneMetrics.overflow}px`);
    assert.ok(phoneMetrics.barHeight > 0 && phoneMetrics.barHeight <= 210, `Edition bar should stay compact on phone, got ${phoneMetrics.barHeight}px`);
    assert.equal(phoneMetrics.sourceControlsHidden, true, "Confirmed source controls must stay collapsed on phone");
    assert.equal(phoneMetrics.rightsPillHidden, true, "Personal purpose must not show duplicate Cá nhân pill on phone");

    await session.evalJs(`window.StudioI18n.setLocale("en", { persist: false })`);
    await new Promise((r) => setTimeout(r, 120));
    const enLocaleCheck = await session.evalJs(`(() => ({
      modeText: document.getElementById("edition-mode-badge")?.textContent.trim() || "",
      rightsHidden: Boolean(document.getElementById("edition-rights-pill")?.hidden),
      toggleText: document.getElementById("edition-source-edit-toggle")?.textContent.trim() || "",
      mergedText: document.getElementById("download-merged-link")?.textContent.trim() || "",
    }))()`);
    assert.equal(enLocaleCheck.modeText, "Read original");
    assert.equal(enLocaleCheck.rightsHidden, true);
    assert.equal(enLocaleCheck.toggleText, "Change");
    assert.ok(enLocaleCheck.mergedText.includes("English (US)"), `Expected EN merged download label: ${enLocaleCheck.mergedText}`);

    // Final CSP & console error checks
    session.assertNoErrors("multilingual-workflow");
    console.log("MULTILINGUAL_WORKFLOW_E2E_OK");
    },
  );
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
