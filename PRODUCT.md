# Product

<!-- impeccable:product-schema 1 -->

## Platform

Localhost-only web application on Windows (`http://127.0.0.1:8765` by default). The legacy native desktop `.exe` (PySide6/Fluent/PyInstaller) shell has been retired.

## Stack

Python 3.11+ with `pypdf>=6.21.4,<7`, a loopback-only Python HTTP server serving local HTML/CSS/JS assets (`src/story_audiobook/web/assets/`, including the 9 shared Sakuga Web Components in `assets/components/`), SQLite project storage under Windows Known Folder `Documents\StoryAudiobook` (including OneDrive-backed Documents), non-secret web defaults in `<library_dir>/web-settings.json` (with `winreg` desktop fallback for the default library and isolated settings for custom `--library`), Windows Credential Manager for API keys keyed by normalized URL, isolated `runtime/` local speech engines (VieNeu, Kokoro, OmniVoice), and FFmpeg (`libmp3lame` on `PATH`). A configured OpenAI-compatible chat API prepares the book script and its Vietnamese translation.

CLI entry points: `python -m story_audiobook` (canonical), `python -m story_audiobook.web` (compatibility alias), and the `story-audiobook` console script, supporting `--port`, `--library`, and `--max-upload-mb`.

## Users

- Readers and audiobook listeners who want to convert EPUB (or text-layer PDF) into multi-voice Vietnamese audiobooks in a clean, distraction-free 4-column Studio workspace.
- Users who want to run the unified 5-phase pipeline continuously (`Auto` + `Start` / `Continue`) or trigger individual phases, inspect translated character dialogue cards alongside synchronized waveform audio playback, and assign/lock voices per character.

## Product purpose

Import an EPUB or text-layer PDF, configure AI/TTS/FFmpeg locally in the browser, run the unified **5-phase Studio pipeline** (`1. Phân tích`, `2. Dịch`, `3. Gán giọng`, `4. Tạo audio`, `5. Ghép audio`) either continuously (`Auto` + `Start` / `Continue`) or step by step, inspect the read-only translated dialogue cards (plus read-only side-by-side translation comparison in step 2) synchronized with waveform audio playback (`↺15 / ▶⏸ / ↻15`, `Playback Speed`, `Auto Scroll`, per-card clip playback), manage character voice assignments/locks and local voice previews (`Giọng đọc`), skip or re-include chapters per volume and run, rename projects globally across runs, switch between existing project runs, delete projects safely from the library, and play, open the local MP3 folder, or download chapter and merged MP3 outputs.

The web Studio intentionally removes the old Quick/Pro mode switch and inline per-line script editing: translated script cards are strictly read-only and are only displayed once a chapter has a complete fresh translation (`translation_state === "complete"`). The dedicated Settings page preloads voice names from local metadata across engines (browse and explicit preview for VieNeu, Kokoro, and OmniVoice). For OmniVoice, users can create a local speaker folder with 1–8 Neutral clips (first primary) plus optional Happy/Sad/Angry clips that fall back to Neutral, batch-add multiple speakers from multi-selected audio files or a common parent folder with explicit review, editable names, and failed-row retry, inspect per-emotion sample counts, edit voices (rename without re-uploading, choose primary Neutral, replace clips, or remove optional emotions) with stable voice IDs and preserved assignments, and delete unused voices with confirmation and in-use protection. Explicit current web limits: creating/deleting new runs, splitting chapters, deleting individual volumes in-browser, editing character profiles/glossary/addressee rules in-browser, and automated pipeline runs for non-`vi` target languages are not yet implemented.

## Capabilities and constraints

EPUB/PDF import, multiple volumes, project versions, character registry, speaker/listener context, local voice synthesis, waveform peak & cue indexing, safe Windows project deletion (reader draining, `.project.lock` probing, atomic trash detach), readiness checks, and API usage accounting all run in the Python/SQLite core.

Keep all existing data protections and backward compatibility with libraries created by earlier releases (`Documents\StoryAudiobook` via Windows Known Folder including OneDrive, `runtime/`, `omnivoice-voices/`, `winreg` fallback on the default library, and Windows Credential Manager secrets by normalized URL). Per-project AI settings remain in each project's SQLite database alongside an option to save defaults for new projects into `<library_dir>/web-settings.json`. AI compatibility contract: pre-scan sends full-volume text and every chat request (including connectivity probes) sends `max_tokens: 131072`, so the configured model/server must accept that output cap and actual source size. Never silently subdivide oversized volumes/chapters, never resend uncertain requests automatically (require explicit one-use `retry_token` confirmation), never grant or bypass API consent implicitly, never hide missing configuration, and never mark stale audio as current.

## Brand commitments

StoryAudiobook uses a crisp **4-column Light Studio** design language: a deep indigo left project rail (`#1E193B` with `#3D3759` active project tiles), bright white workspace columns and read-only translation cards (`#FFFFFF` with hairline `#ECEEF0` / `#E5E7EB` dividers), vivid electric violet primary actions (`#5D36FE` for `+ Create` and the primary run button `Start` / `Continue`), soft mint `Active` voice badges (`#E9F7F2` / `#406756`), lavender-violet waveform bars (`#7C6BE6` / `#908CDB`), and the shared `sakuga-*` Web Components with strict `style-src 'self'` CSP and `prefers-reduced-motion` support.

## Evidence on hand

The `ui-captures/` directory and [UI_REDESIGN_REPORT.md](UI_REDESIGN_REPORT.md) preserve historical captures from the retired desktop interface prior to the web-only refactor. Third-party component and self-hosted font notices are tracked in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and packaged in the distribution alongside the vendored license files (`sakuga-fx.LICENSE.txt`, `nunito.OFL.txt`, `ibm-plex-mono.OFL.txt`).

Web automated verification covers loopback security/CSRF/Origin enforcement, EPUB/PDF upload limits, legacy Windows registry (`winreg`) and Known Folder compatibility, in-browser AI/TTS/FFmpeg settings persistence and explicit probes, 5-phase Studio pipeline execution & blockers, read-only paginated reader & waveform/cue timelines, voice casting & locking, safe Windows project deletion, all 9 shared Sakuga components, and real Chromium/Edge CDP E2E user journeys (desktop, tablet `960×600`, mobile `390×844`, and `prefers-reduced-motion`).

## Product principles

- Keep import, 5-phase production, read-only script reading, voice casting, and waveform listening unified in one 4-column workspace.
- Never display untranslated raw source text as translated reader cards.
- Preserve strict AI consent, uncertain-request `retry_token` protection, and local-only TTS/FFmpeg execution.
- Keep zero external network dependencies in the browser UI (`default-src 'self'`, `style-src 'self'`).
