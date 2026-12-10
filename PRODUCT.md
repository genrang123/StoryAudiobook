# Product

<!-- impeccable:product-schema 1 -->

## Platform

Localhost-only web application on Windows (`http://127.0.0.1:8765` by default). The legacy native desktop `.exe` (PySide6/Fluent/PyInstaller) shell has been retired.

## Stack

Python 3.11+ with `fastapi>=0.115,<1`, `uvicorn>=0.32,<1`, and `pypdf>=6.21.4,<7`, a loopback-only FastAPI/Uvicorn web server (`src/story_audiobook/web/app.py`, routers in `src/story_audiobook/web/routers/`, HTTP middleware in `src/story_audiobook/web/middleware.py`) serving prebuilt offline React 19 + Tailwind CSS + local HTML/CSS/Sakuga assets from `src/story_audiobook/web/static/` (served publicly under `/assets/`, where `index.html` boots a single prebuilt `/assets/studio-react.js` bundle alongside prebuilt `tailwind.css`/theme CSS, self-hosted fonts, canonical Sakuga runtime assets, and the gallery components in `static/components/`, all first-party UI logic authored as ES/JSX modules under `frontend/src/` with workspace config/scripts in `frontend/{package.json,tailwind.config.cjs,scripts/}` and built via the single root npm workspace lock with `npm ci && npm run build` at repo root — `npm run build` within `frontend/` also works — during development; installed Python packages serve prebuilt assets offline without Node.js or npm), SQLite project storage under Windows Known Folder `Documents\StoryAudiobook` (including OneDrive-backed Documents), non-secret web defaults in `<library_dir>/web-settings.json` (with `winreg` desktop fallback for the default library and isolated settings for custom `--library`), Windows Credential Manager for API keys keyed by normalized URL, isolated `runtime/` local speech engines (VieNeu, Kokoro, OmniVoice, eSpeak NG CPU formant, Supertonic 3 CPU English-only), and FFmpeg (`libmp3lame` on `PATH`). A configured OpenAI-compatible chat API prepares the book script and its Vietnamese translation.

CLI entry points: `python -m story_audiobook` (canonical), `python -m story_audiobook.web` (compatibility alias), and the `story-audiobook` console script, supporting `--port`, `--library`, and `--max-upload-mb`.

## Users

- Readers, authors, and audiobook publishers who want to convert EPUB (or text-layer PDF) into multi-voice **Vietnamese (`vi`)**, **US English (`en`)**, or **Simplified Mandarin (`zh`)** audiobooks — either translated or narrated in the original language — inside a clean 4-column Light Studio workspace.
- Users who want to keep multiple language editions side by side in the same project, switch between editions with zero AI calls, edit and audition individual sentences before export, manage per-edition commercial vs. personal voice rights, and inspect synchronized waveform playback.

## Product purpose

Import an EPUB or text-layer PDF, confirm the volume's source language (auto-detected from EPUB metadata or confirmed once per volume, including any BCP47 tag such as `fr`, `ar`, `pt-BR`, `en-GB`, `zh-Hant`), choose the active language edition (`vi`, `en`, `zh`) and per-edition usage purpose (`personal` vs. `commercial`), configure AI/TTS/FFmpeg locally in the browser, and run the unified **5-phase Studio pipeline** (`1. Phân tích`, `2. Dịch`, `3. Gán giọng`, `4. Tạo audio`, `5. Ghép audio`) for one edition per run — either continuously (`Auto` + `Start` / `Continue`) or step by step. When the source matches the target edition, Studio runs in **Read Original** mode (preserving original spelling and script such as UK English or Traditional Chinese and skipping translation).

Users can browse and switch between language editions with zero AI calls, edit individual sentences directly in the Reader or Step 2 comparison view, hear a local preview of the actual edited sentence, resolve stale manual edits marked **Needs review** (**Keep my edit** or **Accept new translation**), assign/lock per-role voices or choose a single commercially eligible voice for the whole book (with dialogue preview and explicit confirmation before overwriting existing assignments), optionally override the local TTS engine per language edition inside the Voice area (`Auto` follows app preference while keeping other editions' outputs pinned), and keep the last published MP3 labeled **Previous export** alongside **Needs rebuild** indicators until audio is rebuilt and merged. Downloads and player tracks are qualified per language. The dedicated Settings page preloads voice names from local metadata across engines (browse and explicit preview for VieNeu, Kokoro, OmniVoice, CPU-only eSpeak NG for US English and Mandarin, and CPU-only English-only Supertonic 3), including grouped OmniVoice voice creation, batch import, editing, and in-use-protected deletion. Commercial export fails closed whenever engine or voice commercial provenance is unverified (including eSpeak NG, Kokoro, and OmniVoice by default). For Supertonic 3 commercial export (English only; entitlement covers official registered presets, not arbitrary manual files or Mandarin), the publisher must explicitly disclose machine-generated narration per [OpenRAIL use restriction (e)](https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE). Explicit current web limits: creating/deleting new runs, splitting chapters, deleting individual volumes in-browser, and editing character profiles/glossary/addressee rules in-browser are not yet implemented.

## Capabilities and constraints

EPUB/PDF import, multiple volumes, project versions, character registry, speaker/listener context, local voice synthesis, waveform peak & cue indexing, safe Windows project deletion (reader draining, `.project.lock` probing, atomic trash detach), readiness checks, and API usage accounting all run in the Python/SQLite core.

Keep all existing data protections and backward compatibility with libraries created by earlier releases (`Documents\StoryAudiobook` via Windows Known Folder including OneDrive, `runtime/`, `omnivoice-voices/`, `winreg` fallback on the default library, and Windows Credential Manager secrets by normalized URL). Per-project AI settings remain in each project's SQLite database alongside an option to save defaults for new projects into `<library_dir>/web-settings.json`. AI compatibility contract: pre-scan sends full-volume text and every chat request (including connectivity probes) sends `max_tokens: 131072`, so the configured model/server must accept that output cap and actual source size. Never silently subdivide oversized volumes/chapters, never resend uncertain requests automatically (require explicit one-use `retry_token` confirmation), never grant or bypass API consent implicitly, never hide missing configuration, and never mark stale audio as current.

## Brand commitments

StoryAudiobook uses a crisp **4-column Light Studio** design language: a deep indigo left project rail (`#1E193B` with `#3D3759` active project tiles), bright white workspace columns and read-only translation cards (`#FFFFFF` with hairline `#ECEEF0` / `#E5E7EB` dividers), vivid electric violet primary actions (`#5D36FE` for `+ Create` and the primary run button `Start` / `Continue`), soft mint `Active` voice badges (`#E9F7F2` / `#406756`), lavender-violet waveform bars (`#7C6BE6` / `#908CDB`), and the shared `sakuga-*` Web Components with strict `style-src 'self'` CSP and `prefers-reduced-motion` support.

## Evidence on hand

The `ui-captures/` directory and [docs/history/UI_REDESIGN_REPORT.md](docs/history/UI_REDESIGN_REPORT.md) preserve historical captures from the retired desktop interface prior to the web-only refactor. Third-party component and self-hosted font notices are tracked in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and packaged in the distribution alongside the vendored license files (`sakuga-fx.LICENSE.txt`, `nunito.OFL.txt`, `ibm-plex-mono.OFL.txt`).

Web automated verification covers loopback security/CSRF/Origin enforcement, EPUB/PDF upload limits, legacy Windows registry (`winreg`) and Known Folder compatibility, in-browser AI/TTS/FFmpeg settings persistence and explicit probes, 5-phase Studio pipeline execution & blockers, read-only paginated reader & waveform/cue timelines, voice casting & locking, safe Windows project deletion, all 9 shared Sakuga components, and real Chromium/Edge CDP E2E user journeys (desktop, tablet `960×600`, mobile `390×844`, and `prefers-reduced-motion`).

## Product principles

- Keep import, multilingual edition selection, 5-phase production, per-sentence review/editing, voice casting, and waveform listening unified in one 4-column workspace.
- Never display untranslated raw source text as translated reader cards; keep Read Original mode explicitly labeled and separated.
- Preserve strict AI consent (including active language edition), uncertain-request `retry_token` protection, per-edition commercial rights gating, stale-revision guards, and local-only TTS/FFmpeg execution.
- Keep zero external network dependencies in the browser UI (`default-src 'self'`, `style-src 'self'`).
