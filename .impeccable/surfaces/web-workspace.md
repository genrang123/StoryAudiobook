# Web Audiobook Workspace (4-Column Light Studio)

Mode: Operate. The Studio shell lives in `frontend/src/app/`, the reader and player in `frontend/src/features/`, and their styles in `frontend/src/styles/`. FastAPI serves the packaged UI from `src/story_audiobook/web/static/` through `src/story_audiobook/web/routers/static.py`.

## Direction contract

THESIS: Import an EPUB or text-layer PDF and produce multi-voice Vietnamese audiobooks in one crisp 4-column light Studio workspace powered by the unified 5-phase pipeline, read-only translated dialogue cards, synchronized waveform player, and Active Voices panel.

OWN-WORLD: 4-column Light Studio (`#1E193B` dark indigo project rail with `#3D3759` active tiles, `#FFFFFF` workspace columns and cards with `#ECEEF0` / `#E7E9EB` hairline dividers, `#5D36FE` vivid violet primary CTAs, `#E9F7F2` / `#406756` mint `Active` badges, `#7C6BE6` / `#E2E4EC` waveform bars, `#111827` primary text, `#6B7280` muted metadata). Built with the 9 shared Sakuga Web Components under strict `default-src 'self'; style-src 'self'` CSP with zero external requests and zero inline `<style>`.

FIRST VIEWPORT:
- Column 1 (`63–76px`): Brand mark, `+ Create` violet square button, project tiles, Settings gear.
- Column 2 (`206–268px`): `Volume / Episode` selector (`<sakuga-select>`) + `+` append trigger and scrollable chapter list (`Chapter N`, title, `duration · words`).
- Column 3 (`1fr`): Header (`{Project} - Tập {V} Chapter {N}`, subtitle, compact 5-phase `<sakuga-progress mode="steps">`, `⋯` menu), windowed read-only translated cards (strictly hidden when untranslated; `<= 150` DOM cards mounted), and fixed bottom waveform dock (`<canvas>`, `#seek-range`, `↺15 / ▶⏸ / ↻15`, volume popover `<sakuga-slider>`, `Playback Speed`, `Auto Scroll`).
- Column 4 (`221–292px`): `Generate Output` + `Export Final Output` buttons, conditional active job box (hidden at rest), and scrollable `Active Voices` list with local SVG circular avatars and `Active` / `Assign` / `View details` controls.

RESPONSIVE & OPERATE GUARANTEES:
- Tablet (`768px..1019px`, tested at `960×600`): 3 columns visible; Output & Voices slide out as a right drawer without interrupting audio playback.
- Mobile (`<= 767px`, tested at `390×844`): compact `#1E193B` topbar + full-width reader & waveform dock + Library/Chapters and Output/Voices slide drawers; `Escape` closes drawers and restores focus; `0px` horizontal overflow.
- Settings opens as a dedicated page (`#settings-page`, URL `#settings`) with a back button. `#settings/tts` opens the offline voice library directly (browse and explicit preview for VieNeu, Kokoro, and OmniVoice; OmniVoice detail view, neutral-first 1–8 clip create/edit/delete with in-use protection, and batch-add with review and failed-row retry).
- All dialogs use native `<dialog>` with focus restoration and Sakuga form controls (`#create-dialog`, `#phase-dialog`, `#voice-dialog`, `#omni-add-voice-dialog`, `#omni-batch-voice-dialog`, `#omni-delete-voice-dialog`, `#consent-dialog`, `#uncertain-dialog`, `#delete-dialog`).
