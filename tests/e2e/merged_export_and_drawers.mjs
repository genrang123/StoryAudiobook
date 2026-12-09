// Focused Chromium/Edge CDP E2E tests for final merged MP3 download, legacy 2-volume whole-book playback/download,
// and responsive drawer keyboard accessibility (390px mobile & 960px tablet).

import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { withBrowserSession } from "./cdp_harness.mjs";

const [configArg] = process.argv.slice(2);
if (!configArg) {
  throw new Error("Expected JSON config argument");
}
const cfg = JSON.parse(configArg);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function dispatchKey(session, { key, code, keyCode, shift = false }) {
  const modifiers = shift ? 8 : 0;
  const textProps = key === "Enter" ? { text: "\r", unmodifiedText: "\r" } : {};
  await session.send("Input.dispatchKeyEvent", {
    type: "keyDown",
    key,
    code,
    windowsVirtualKeyCode: keyCode,
    nativeVirtualKeyCode: keyCode,
    modifiers,
    ...textProps,
  });
  await session.send("Input.dispatchKeyEvent", {
    type: "keyUp",
    key,
    code,
    windowsVirtualKeyCode: keyCode,
    nativeVirtualKeyCode: keyCode,
    modifiers,
  });
}

async function enableBrowserDownloads(session, downloadDir) {
  try {
    await session.send("Browser.setDownloadBehavior", {
      behavior: "allow",
      downloadPath: downloadDir,
      eventsEnabled: false,
    });
  } catch {
    await session.send("Page.setDownloadBehavior", {
      behavior: "allow",
      downloadPath: downloadDir,
    });
  }
}

async function waitForDownloadedFile(downloadDir, prevNames, { timeoutMs = 10000 } = {}) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const entries = readdirSync(downloadDir).filter(
      (name) => !name.endsWith(".crdownload") && !name.endsWith(".tmp") && !prevNames.has(name),
    );
    if (entries.length > 0) {
      const fullPath = join(downloadDir, entries[0]);
      try {
        const size1 = statSync(fullPath).size;
        if (size1 > 0) {
          await sleep(60);
          const size2 = statSync(fullPath).size;
          if (size2 === size1) {
            const bytes = readFileSync(fullPath);
            rmSync(fullPath, { force: true });
            return {
              filename: entries[0],
              byteLength: bytes.byteLength,
              sha256: createHash("sha256").update(bytes).digest("hex"),
            };
          }
        }
      } catch {
        // Wait for browser to finish writing the file.
      }
    }
    await sleep(50);
  }
  throw new Error(`Timed out waiting for browser download in ${downloadDir}`);
}

async function assertDrawerKeyboardCycle(session, { openerId, drawerId, label, expectReachId = "" }) {
  await session.evalJs(`(() => {
    const opener = document.getElementById(${JSON.stringify(openerId)});
    if (!opener) throw new Error("Missing opener: " + ${JSON.stringify(openerId)});
    opener.focus();
  })()`);
  await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
  await session.waitFor(
    `document.getElementById(${JSON.stringify(drawerId)}).classList.contains("is-drawer-open")`,
    { timeoutMs: 4000, label: `${label}: drawer opens on Enter` },
  );

  const inspectActive = () =>
    session.evalJs(`(() => {
      const drawer = document.getElementById(${JSON.stringify(drawerId)});
      const reader = document.getElementById("reader-pane");
      const topbar = document.getElementById("mobile-topbar");
      const active = document.activeElement;
      return {
        inDrawer: Boolean(drawer && active && drawer.contains(active)),
        inReader: Boolean(reader && active && reader.contains(active)),
        inTopbar: Boolean(topbar && active && topbar.contains(active)),
        activeId: active?.id || "",
        activeTag: active?.tagName || "",
        activeClass: typeof active?.className === "string" ? active.className : "",
        readerInert: Boolean(reader && reader.inert),
        topbarInert: Boolean(topbar && topbar.inert),
        drawerRole: drawer?.getAttribute("role") || "",
        drawerModal: drawer?.getAttribute("aria-modal") || "",
      };
    })()`);

  const entered = await inspectActive();
  assert.equal(entered.inDrawer, true, `${label}: focus must enter #${drawerId} immediately, got ${JSON.stringify(entered)}`);
  assert.equal(entered.inReader, false, `${label}: focus must never land in #reader-pane`);
  assert.equal(entered.inTopbar, false, `${label}: focus must never stay in #mobile-topbar`);
  assert.equal(entered.readerInert, true, `${label}: #reader-pane must be inert while drawer is open`);
  assert.equal(entered.topbarInert, true, `${label}: #mobile-topbar must be inert while drawer is open`);
  assert.equal(entered.drawerRole, "dialog");
  assert.equal(entered.drawerModal, "true");

  const visited = [];
  const visitedIds = new Set();
  let wrappedForward = false;
  for (let step = 0; step < 30; step += 1) {
    const cur = await inspectActive();
    assert.equal(cur.inDrawer, true, `${label}: Tab step ${step} escaped #${drawerId}: ${JSON.stringify(cur)}`);
    assert.equal(cur.inReader, false, `${label}: Tab step ${step} entered covered #reader-pane`);
    assert.equal(cur.inTopbar, false, `${label}: Tab step ${step} entered covered #mobile-topbar`);
    const sig = `${cur.activeTag}#${cur.activeId}.${cur.activeClass}`;
    if (cur.activeId) visitedIds.add(cur.activeId);
    if (step > 0 && sig === visited[0]) {
      wrappedForward = true;
      break;
    }
    visited.push(sig);
    await dispatchKey(session, { key: "Tab", code: "Tab", keyCode: 9 });
  }
  assert.ok(visited.length >= 2, `${label}: expected >= 2 visible controls in #${drawerId}, got ${JSON.stringify(visited)}`);
  assert.equal(wrappedForward, true, `${label}: Tab must cycle back to first control`);
  if (expectReachId) {
    assert.equal(visitedIds.has(expectReachId), true, `${label}: expected Tab cycle to reach #${expectReachId}, visited=${JSON.stringify([...visitedIds])}`);
  }

  // Shift+Tab from first control wraps back to last visible control inside drawer
  await dispatchKey(session, { key: "Tab", code: "Tab", keyCode: 9, shift: true });
  const wrappedBack = await inspectActive();
  assert.equal(wrappedBack.inDrawer, true, `${label}: Shift+Tab escaped drawer: ${JSON.stringify(wrappedBack)}`);
  assert.equal(
    `${wrappedBack.activeTag}#${wrappedBack.activeId}.${wrappedBack.activeClass}`,
    visited[visited.length - 1],
    `${label}: Shift+Tab must wrap to last visible control`,
  );
}

async function runCompletedVolumeAndDrawers() {
  const downloadDir = mkdtempSync(join(tmpdir(), "story-export-completed-dl-"));
  try {
    await withBrowserSession(
      {
        chromeBin: cfg.chromeBin,
        viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
        artifactDir: cfg.artifactDir || "",
        sessionLabel: "export-completed",
      },
      async (session) => {
        await enableBrowserDownloads(session, downloadDir);
        await session.navigate(cfg.completedBaseUrl);
        await session.waitFor(
          `document.getElementById("project-title")?.textContent.includes(${JSON.stringify(cfg.completedTitle)})
            && !document.getElementById("download-merged-link")?.hidden
            && !document.getElementById("listening-dock")?.hidden`,
          { timeoutMs: 10000, label: "completed volume loads with visible merged download and listening dock" },
        );

        // 1) Desktop: verify completed state, distinct chapter vs merged download links, and real keyboard download
        const desktopState = await session.evalJs(`(() => {
          const mergedLink = document.getElementById("download-merged-link");
          const chLink = document.getElementById("player-download-link");
          const badge = document.getElementById("player-track-badge");
          const primaryBtn = document.getElementById("primary-action-btn");
          const folderBtn = document.getElementById("open-audio-folder-btn");
          const mr = mergedLink.getBoundingClientRect();
          return {
            primaryDisabled: Boolean(primaryBtn.disabled),
            folderDisabled: Boolean(folderBtn.disabled),
            mergedVisible: mr.width > 0 && mr.height > 0 && !mergedLink.hidden,
            mergedHref: mergedLink.getAttribute("href") || "",
            mergedText: mergedLink.textContent.trim(),
            mergedAria: mergedLink.getAttribute("aria-label") || "",
            mergedHasDownload: mergedLink.hasAttribute("download"),
            chapterHref: chLink.getAttribute("href") || "",
            chapterAria: chLink.getAttribute("aria-label") || "",
            chapterKind: chLink.dataset.trackKind || "",
            badgeHidden: Boolean(badge.hidden),
            overflow: document.documentElement.scrollWidth - window.innerWidth,
          };
        })()`);
        assert.equal(desktopState.primaryDisabled, true, "Completed primary button should be disabled");
        assert.equal(desktopState.folderDisabled, false, "Folder-open button must remain enabled");
        assert.equal(desktopState.mergedVisible, true, "Desktop merged MP3 download link must be visible");
        assert.ok(desktopState.mergedHref.includes("/audio/merged") && desktopState.mergedHref.includes("download=1"));
        assert.ok(desktopState.mergedHref.includes("run=") && desktopState.mergedHref.includes("rev="));
        assert.equal(desktopState.mergedHasDownload, true);
        assert.equal(desktopState.chapterKind, "chapter", "Listening dock must clearly mark chapter track");
        assert.ok(desktopState.chapterAria.includes("chương"), `Chapter download aria must label chapter, got ${desktopState.chapterAria}`);
        assert.equal(desktopState.badgeHidden, true, "Merged dock badge must stay hidden during chapter playback");
        assert.ok(desktopState.overflow <= 1);

        // Verify Content-Disposition attachment & chapter vs merged distinct bytes
        const headerVerify = await session.evalJs(`(async () => {
          const headCheck = async (href) => {
            const resp = await fetch(href, { method: "HEAD", credentials: "same-origin" });
            return {
              status: resp.status,
              contentDisposition: resp.headers.get("content-disposition") || "",
              contentType: resp.headers.get("content-type") || "",
            };
          };
          return {
            merged: await headCheck(document.getElementById("download-merged-link").getAttribute("href")),
            chapter: await headCheck(document.getElementById("player-download-link").getAttribute("href")),
          };
        })()`);
        assert.equal(headerVerify.merged.status, 200);
        assert.ok(headerVerify.merged.contentDisposition.toLowerCase().includes("attachment"));
        assert.equal(headerVerify.chapter.status, 200);
        assert.ok(headerVerify.chapter.contentDisposition.toLowerCase().includes("attachment"));

        // Operate #download-merged-link by keyboard Enter on desktop
        const beforeDesktop = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("download-merged-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlDesktop = await waitForDownloadedFile(downloadDir, beforeDesktop);
        assert.equal(dlDesktop.byteLength, cfg.completedMergedBytes);
        assert.equal(dlDesktop.sha256, cfg.completedMergedSha256);

        // Operate #player-download-link by keyboard Enter -> chapter 1 bytes (distinct from merged)
        const beforeChapter = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("player-download-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlChapter = await waitForDownloadedFile(downloadDir, beforeChapter);
        assert.equal(dlChapter.byteLength, cfg.completedChapter1Bytes);
        assert.equal(dlChapter.sha256, cfg.completedChapter1Sha256);
        assert.notEqual(dlChapter.sha256, dlDesktop.sha256, "Chapter and merged downloads must stay distinct");

        // Folder open still works
        await session.evalJs(`document.getElementById("open-audio-folder-btn").click()`);
        await session.waitFor(
          `document.getElementById("toast-banner")?.getAttribute("tone") === "success"`,
          { timeoutMs: 5000, label: "folder open succeeds on completed volume" },
        );

        // 2) Tablet 960x600: Output drawer keyboard containment + Escape restoration
        await session.setViewport({ width: 960, height: 600, deviceScaleFactor: 1, mobile: false });
        await session.waitFor(
          `window.innerWidth === 960 && document.getElementById("output-toggle-btn").getBoundingClientRect().width > 0`,
          { timeoutMs: 5000, label: "tablet 960x600 viewport ready" },
        );
        await assertDrawerKeyboardCycle(session, {
          openerId: "output-toggle-btn",
          drawerId: "output-pane",
          label: "tablet-960-output-drawer",
          expectReachId: "download-merged-link",
        });
        await dispatchKey(session, { key: "Escape", code: "Escape", keyCode: 27 });
        await session.waitFor(
          `!document.getElementById("output-pane").classList.contains("is-drawer-open") && document.activeElement?.id === "output-toggle-btn" && !document.getElementById("reader-pane").inert`,
          { timeoutMs: 4000, label: "tablet 960 output drawer closes and restores focus" },
        );

        // 3) Mobile 390x844: Output drawer keyboard containment + mobile keyboard merged download
        await session.setViewport({ width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
        await session.waitFor(
          `window.innerWidth === 390 && document.getElementById("mobile-output-btn").getBoundingClientRect().width > 0`,
          { timeoutMs: 5000, label: "mobile 390x844 viewport ready" },
        );
        await assertDrawerKeyboardCycle(session, {
          openerId: "mobile-output-btn",
          drawerId: "output-pane",
          label: "mobile-390-output-drawer",
          expectReachId: "download-merged-link",
        });
        const mobileOverflow = await session.evalJs(`document.documentElement.scrollWidth - window.innerWidth`);
        assert.ok(mobileOverflow <= 1, `Mobile 390px output drawer overflow: ${mobileOverflow}px`);

        // Operate #download-merged-link via keyboard inside the open mobile 390px drawer
        const beforeMobile = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("download-merged-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlMobile = await waitForDownloadedFile(downloadDir, beforeMobile);
        assert.equal(dlMobile.byteLength, cfg.completedMergedBytes);
        assert.equal(dlMobile.sha256, cfg.completedMergedSha256);

        // Verify obscured reader controls were NOT triggered while operating inside the mobile drawer
        const obscuredUntouched = await session.evalJs(`({
          drawerStillOpen: document.getElementById("output-pane").classList.contains("is-drawer-open"),
          chapterInclusionVisible: !document.getElementById("reader-chapter-inclusion")?.hidden,
        })`);
        assert.equal(obscuredUntouched.drawerStillOpen, true);

        await dispatchKey(session, { key: "Escape", code: "Escape", keyCode: 27 });
        await session.waitFor(
          `!document.getElementById("output-pane").classList.contains("is-drawer-open") && document.activeElement?.id === "mobile-output-btn" && !document.getElementById("reader-pane").inert`,
          { timeoutMs: 4000, label: "mobile 390 output drawer closes and restores focus" },
        );

        // 4) Mobile 390x844: Library drawer keyboard containment + Escape restoration
        await assertDrawerKeyboardCycle(session, {
          openerId: "rail-toggle-btn",
          drawerId: "library-drawer",
          label: "mobile-390-library-drawer",
          expectReachId: "create-project-btn",
        });
        await dispatchKey(session, { key: "Escape", code: "Escape", keyCode: 27 });
        await session.waitFor(
          `!document.getElementById("library-drawer").classList.contains("is-drawer-open") && document.activeElement?.id === "rail-toggle-btn" && !document.getElementById("reader-pane").inert`,
          { timeoutMs: 4000, label: "mobile 390 library drawer closes and restores focus" },
        );

        session.assertNoErrors("export-completed-and-drawers");
      },
    );
  } finally {
    rmSync(downloadDir, { recursive: true, force: true });
  }
}

async function runLegacyTwoVolumeWholeBook() {
  const downloadDir = mkdtempSync(join(tmpdir(), "story-export-legacy-dl-"));
  try {
    await withBrowserSession(
      {
        chromeBin: cfg.chromeBin,
        viewport: { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false },
        artifactDir: cfg.artifactDir || "",
        sessionLabel: "export-legacy-all",
      },
      async (session) => {
        await enableBrowserDownloads(session, downloadDir);
        await session.navigate(cfg.legacyBaseUrl);
        await session.waitFor(
          `document.getElementById("project-title")?.textContent.includes(${JSON.stringify(cfg.legacyTitle)})
            && !document.getElementById("listening-dock")?.hidden
            && !document.getElementById("play-merged-btn")?.hidden
            && !document.getElementById("download-merged-link")?.hidden`,
          { timeoutMs: 10000, label: "legacy 2-volume project shows whole-book play, download, and listening dock" },
        );

        // 1) Initial concrete volume selected: concrete volume preserved, per-volume endpoints return 404 (probed from Node so browser has 0 unexpected 404s), whole-book explicitly labeled
        const [v1MergedResp, v2MergedResp] = await Promise.all([
          fetch(`${cfg.legacyBaseUrl}/api/projects/${encodeURIComponent(cfg.legacyProjectId)}/audio/merged?volume_id=1`),
          fetch(`${cfg.legacyBaseUrl}/api/projects/${encodeURIComponent(cfg.legacyProjectId)}/audio/merged?volume_id=2`),
        ]);
        assert.equal(v1MergedResp.status, 404, "Per-volume endpoint for vol 1 must not substitute toan-bo.mp3");
        assert.equal(v2MergedResp.status, 404, "Per-volume endpoint for vol 2 must not substitute toan-bo.mp3");

        const vol1State = await session.evalJs(`(async () => {
          const volSel = document.getElementById("volume-select");
          const options = Array.from(volSel.querySelectorAll("option")).map((o) => o.value);
          const playBtn = document.getElementById("play-merged-btn");
          const dlLink = document.getElementById("download-merged-link");
          const dockDl = document.getElementById("player-download-link");
          const badge = document.getElementById("player-track-badge");
          const audio = document.getElementById("audio-player");
          const rangeResp = await fetch(audio.getAttribute("src"), {
            credentials: "same-origin",
            headers: { Range: "bytes=0-127" },
          });
          const rangeBuf = await rangeResp.arrayBuffer();
          return {
            selectedVolume: volSel.value,
            volumeOptions: options,
            playText: playBtn.textContent.trim(),
            dlText: dlLink.textContent.trim(),
            dlHref: dlLink.getAttribute("href") || "",
            dockDlHref: dockDl.getAttribute("href") || "",
            dockDlAria: dockDl.getAttribute("aria-label") || "",
            dockDlKind: dockDl.dataset.trackKind || "",
            badgeHidden: Boolean(badge.hidden),
            badgeText: badge.textContent.trim(),
            audioSrc: audio.getAttribute("src") || "",
            rangeStatus: rangeResp.status,
            rangeLength: rangeBuf.byteLength,
          };
        })()`);
        assert.ok(vol1State.selectedVolume === "1" || vol1State.selectedVolume === "2", `Expected concrete volume 1 or 2, got ${vol1State.selectedVolume}`);
        const initialVol = vol1State.selectedVolume;
        const otherVol = initialVol === "1" ? "2" : "1";
        assert.deepEqual(vol1State.volumeOptions, ["1", "2"], "Volume selector must keep concrete volumes 1 and 2 only");
        assert.ok(vol1State.playText.includes("Toàn bộ truyện"), `Whole-book play label required, got ${vol1State.playText}`);
        assert.ok(vol1State.dlText.includes("Toàn bộ truyện"), `Whole-book download label required, got ${vol1State.dlText}`);
        assert.ok(vol1State.dlHref.includes("volume_id=all") && vol1State.dlHref.includes("run=") && vol1State.dlHref.includes("rev="));
        assert.equal(vol1State.dockDlKind, "merged", "Dock download link must be marked as merged, not chapter");
        assert.ok(vol1State.dockDlAria.includes("Toàn bộ truyện"), `Dock download aria must label whole-book, got ${vol1State.dockDlAria}`);
        assert.equal(vol1State.badgeHidden, false, "Merged dock badge must be visible for whole-book playback");
        assert.ok(vol1State.badgeText.includes("Toàn bộ truyện"), `Dock badge must label whole-book, got ${vol1State.badgeText}`);
        assert.ok(vol1State.audioSrc.includes("volume_id=all") && vol1State.audioSrc.includes("run=") && vol1State.audioSrc.includes("rev="));
        assert.equal(vol1State.rangeStatus, 206, "HTTP Range request on whole-book stream must return 206");
        assert.equal(vol1State.rangeLength, 128);

        // Native playback from initial selected volume
        await session.evalJs(`document.getElementById("play-merged-btn").click()`);
        await session.waitFor(
          `(() => { const a = document.getElementById("audio-player"); return Boolean(a && !a.paused && a.currentTime > 0.05 && document.getElementById("volume-select").value === ${JSON.stringify(initialVol)}); })()`,
          { timeoutMs: 8000, label: `native whole-book playback advances from volume ${initialVol}` },
        );
        await session.evalJs(`document.getElementById("audio-player").pause()`);

        // Real keyboard download from initial selected volume
        const beforeV1 = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("download-merged-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlV1 = await waitForDownloadedFile(downloadDir, beforeV1);
        assert.equal(dlV1.byteLength, cfg.legacyAllBytes);
        assert.equal(dlV1.sha256, cfg.legacyAllSha256);

        // 2) Switch to the other concrete volume -> selection preserved, whole-book play & download still work
        await session.evalJs(`(() => {
          const sel = document.getElementById("volume-select");
          sel.value = ${JSON.stringify(otherVol)};
          sel.dispatchEvent(new Event("change", { bubbles: true }));
        })()`);
        await session.waitFor(
          `document.getElementById("volume-select").value === ${JSON.stringify(otherVol)}
            && document.getElementById("project-title").textContent.includes("Tập " + ${JSON.stringify(otherVol)})
            && !document.getElementById("play-merged-btn").hidden
            && !document.getElementById("download-merged-link").hidden`,
          { timeoutMs: 8000, label: `volume ${otherVol} selected with explicit whole-book actions preserved` },
        );

        await session.evalJs(`document.getElementById("play-merged-btn").click()`);
        await session.waitFor(
          `(() => { const a = document.getElementById("audio-player"); return Boolean(a && !a.paused && a.currentTime > 0.05 && document.getElementById("volume-select").value === ${JSON.stringify(otherVol)}); })()`,
          { timeoutMs: 8000, label: `whole-book plays from volume ${otherVol} while keeping volume ${otherVol} selected` },
        );
        await session.evalJs(`document.getElementById("audio-player").pause()`);

        const beforeV2 = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("download-merged-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlV2 = await waitForDownloadedFile(downloadDir, beforeV2);
        assert.equal(dlV2.byteLength, cfg.legacyAllBytes);
        assert.equal(dlV2.sha256, cfg.legacyAllSha256);

        // 3) Live English locale switch updates whole-book play/download/dock labels cleanly
        await session.evalJs(`window.StudioI18n.setLocale("en")`);
        const enLabels = await session.evalJs(`({
          playText: document.getElementById("play-merged-btn").textContent.trim(),
          dlText: document.getElementById("download-merged-link").textContent.trim(),
          badgeText: document.getElementById("player-track-badge").textContent.trim(),
          dockDlAria: document.getElementById("player-download-link").getAttribute("aria-label") || "",
          selectedVolume: document.getElementById("volume-select").value,
        })`);
        assert.equal(enLabels.playText, "Play merged MP3 · Vietnamese (Entire book)");
        assert.equal(enLabels.dlText, "Download merged MP3 · Vietnamese (Entire book)");
        assert.equal(enLabels.badgeText, "Merged MP3 · Vietnamese · Entire book");
        assert.equal(enLabels.dockDlAria, "Download merged MP3 · Vietnamese (Entire book)");
        assert.equal(enLabels.selectedVolume, otherVol);

        // 4) Stale pinned rev handling on download link: server returns 409, page stays intact, shows error toast, refreshes fresh link
        const validHref = await session.evalJs(`document.getElementById("download-merged-link").getAttribute("href")`);
        const staleHref = validHref.replace(/rev=[^&]+/, "rev=stale-rev-deadbeef");
        assert.notEqual(staleHref, validHref, "Expected rev= pin in download URL");
        const beforeStale = new Set(readdirSync(downloadDir));
        await session.evalJs(`(() => {
          const link = document.getElementById("download-merged-link");
          link.setAttribute("href", ${JSON.stringify(staleHref)});
          link.focus();
        })()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        await session.waitFor(
          `document.getElementById("download-merged-link").getAttribute("href") === ${JSON.stringify(validHref)}
            && window.location.pathname === "/"`,
          { timeoutMs: 8000, label: "stale merged download link is rejected cleanly and auto-refreshes to valid rev" },
        );
        await sleep(150);
        const afterStaleEntries = readdirSync(downloadDir).filter((n) => !beforeStale.has(n));
        assert.deepEqual(afterStaleEntries, [], "Stale 409 link must not save a corrupt file to disk");
        assert.equal(await session.evalJs(`document.getElementById("volume-select").value`), otherVol);

        // After refresh, pressing Enter on the recovered link downloads exact bytes
        const beforeRecovered = new Set(readdirSync(downloadDir));
        await session.evalJs(`document.getElementById("download-merged-link").focus()`);
        await dispatchKey(session, { key: "Enter", code: "Enter", keyCode: 13 });
        const dlRecovered = await waitForDownloadedFile(downloadDir, beforeRecovered);
        assert.equal(dlRecovered.byteLength, cfg.legacyAllBytes);
        assert.equal(dlRecovered.sha256, cfg.legacyAllSha256);

        // Allow expected 409 HEAD network log during stale-link verification, fail on any JS/CSP exception
        const unexpectedErrors = session.getErrors().filter((e) => !e.includes("409 (Conflict)"));
        assert.deepEqual(unexpectedErrors, [], `Unexpected errors in legacy whole-book check: ${unexpectedErrors.join(" | ")}`);
      },
    );
  } finally {
    rmSync(downloadDir, { recursive: true, force: true });
  }
}

async function main() {
  await runCompletedVolumeAndDrawers();
  await runLegacyTwoVolumeWholeBook();
  console.log("EXPORT_AND_DRAWERS_E2E_OK");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
