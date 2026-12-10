---
name: StoryAudiobook
description: Localhost-only Windows 4-column light audiobook studio built with shared Sakuga Web Components, read-only translated dialogue cards, synchronized waveform player, and 5-phase pipeline controls.
colors:
  rail: "#1E193B"
  rail-active: "#3D3759"
  rail-ink: "#FFFFFF"
  rail-muted: "#D6D3E8"
  bg: "#FFFFFF"
  surface: "#F8F9FB"
  divider: "#ECEEF0"
  divider-right: "#E7E9EB"
  border: "#E5E7EB"
  border-strong: "#D1D5DB"
  ink: "#111827"
  ink-secondary: "#1F2937"
  muted: "#6B7280"
  primary: "#5D36FE"
  primary-hover: "#4B28E0"
  primary-active: "#3F1FC7"
  primary-soft: "#F3F0FF"
  active-bg: "#E9F7F2"
  active-ink: "#406756"
  wave-played: "#7C6BE6"
  wave-rest: "#E2E4EC"
  danger: "#DC2626"
  danger-bg: "#FEF2F2"
  danger-border: "#FECACA"
  warning-bg: "#FFFBEB"
  warning-border: "#FDE68A"
  warning-ink: "#92400E"
typography:
  reader-title:
    fontFamily: Nunito
    fontSize: "16.5px"
    fontWeight: 700
    lineHeight: "1.25"
  modal-title:
    fontFamily: Nunito
    fontSize: "16px"
    fontWeight: 700
  pane-heading:
    fontFamily: Nunito
    fontSize: "12.5px"
    fontWeight: 700
  card-body:
    fontFamily: Nunito
    fontSize: "13.5px"
    lineHeight: "1.62"
  metadata:
    fontFamily: Nunito
    fontSize: "11px"
  mono-data:
    fontFamily: '"IBM Plex Mono", ui-monospace, "Cascadia Mono", Consolas, monospace'
    fontSize: "12px"
rounded:
  badge: "6px"
  control: "8px"
  tile: "10px"
  card: "12px"
  pill: "999px"
---

# Design System: StoryAudiobook

## Overview

**Creative North Star: "4-Column Light Audiobook Studio with Shared Sakuga Components"**

A crisp light workspace (`#FFFFFF`) anchored by a deep indigo icon project rail (`#1E193B`), clean hairline column dividers (`#ECEEF0` / `#E7E9EB`), electric violet primary actions (`#5D36FE`), soft mint ready/success status pills (`#E9F7F2` / `#406756`), and lavender-violet waveform playback (`#7C6BE6`). All interactive controls use the shared local Sakuga Web Component set (`sakuga-button`, `sakuga-select`, `sakuga-toggle`, `sakuga-checkbox`, `sakuga-slider`, `sakuga-progress`, `sakuga-input`, `sakuga-toast`, `sakuga-tabs`) styled strictly through external stylesheets (`style-src 'self'`, zero inline `<style>`, zero external URLs).

## Layout (4-Column Studio Grid)

- **Desktop (`>= 1020px`, calibrated for `1037×647` and `1440×900`):**
  - `grid-template-columns: clamp(63px, 6.1vw, 76px) clamp(206px, 20vw, 268px) minmax(0, 1fr) clamp(221px, 21.3vw, 292px);`
  - `height: 100dvh; overflow: hidden;` with independent vertical scroll inside the project rail, chapter list, read-only reader card stream, and Active Voices panel.
  - **Column 1 (`#project-rail`, `#1E193B`):** Open-book brand mark, `+ Create` violet tile (`#5D36FE`), active/inactive project tiles (`#3D3759` selected), and bottom Settings gear button.
  - **Column 2 (`#chapter-pane`, `#FFFFFF`):** `Volume / Episode` label + `+` append volume trigger, `<sakuga-select id="volume-select">`, and scrollable chapter list (`Chapter N`, title, `duration · words` metadata).
  - **Column 3 (`#reader-pane`, `#FFFFFF`):** Compact header (`{Project} - Tập {V} Chapter {N}`, subtitle, compact 5-phase `<sakuga-progress mode="steps">`, discreet `⋯` menu), windowed read-only translated dialogue cards (`<= 150` DOM cards mounted at once), and fixed bottom waveform player dock (`#listening-dock` with `<canvas id="waveform-canvas">`, `#seek-range`, `↺15 / ▶⏸ / ↻15`, volume popover `<sakuga-slider>`, `Playback Speed`, and `Auto Scroll`).
  - **Column 4 (`#output-pane`, `#FFFFFF`):** Full-width `Generate Output` (`#5D36FE`) and `Export Final Output` buttons, conditional active job/blocker card (hidden at rest), and scrollable `Giọng đọc` (`Giọng đọc · {Project}`) list with local CSP-safe SVG circular avatars and `Gán giọng` / `Đổi giọng` controls.
- **Tablet / Compact Desktop (`768px..1019px`, tested at `960×600`):** 3 columns visible (`#project-rail` + `#chapter-pane` + `#reader-pane`); `#output-pane` opens as a slide-over right drawer toggled from `#output-toggle-btn` (`Escape` closes and restores focus without interrupting audio).
- **Mobile (`<= 767px`, tested at `390×844`):** Compact `#1E193B` topbar with `Thư viện`, `Giọng & Xuất`, and `Cài đặt` buttons; full-width reader + waveform dock on safe-area; slide-over drawers for Library+Chapters and Output+Voices with `0px` horizontal overflow.

## Colors & Tokens

Design tokens are defined in `src/story_audiobook/web/static/components/sakuga-tokens.css` and `frontend/src/styles/theme/` (compiled to `src/story_audiobook/web/static/styles.css`, served publicly at `/assets/styles.css`). High-contrast overrides (`@media (prefers-contrast: more)`) darken `--studio-active-ink` to `#1B7D46` and strengthen borders/muted ink.

## Typography & Browser Surfaces

- Self-hosted `"Nunito"` (complete variable WOFF2 normal & italic `200..1000`, full Latin / Latin-Ext / Vietnamese NFC + NFD coverage via `/assets/fonts.css`) with `"Segoe UI", system-ui, -apple-system, BlinkMacSystemFont, sans-serif` fallback throughout Studio UI, reader text, dialogs, specialty workspaces, and all Shadow DOM Sakuga controls (including real italic 800/900 on Sakuga action buttons and progress badges).
- Self-hosted `"IBM Plex Mono"` (complete regular 400 WOFF2, full Latin / Latin-Ext / Vietnamese NFC + NFD coverage) with `ui-monospace, "Cascadia Mono", Consolas, monospace` fallback for `--font-mono` technical fields, URLs, model IDs, code snippets, and job log timestamps.
- `font-variant-numeric: tabular-nums` on clocks, durations, word counts, and token tables.
- Custom thin scrollbars, subtle violet `::selection`, `caret-color: #5D36FE`, and crisp `2px solid #5D36FE` `:focus-visible` outlines.

## Sakuga VFX & Shared Components

- Shared canonical engine (`sakuga-core.js`), canonical slider (`sakuga-slider.js`), tokens/controls CSS, and gallery shell/CSS (`demo.html`, `demo.css`) live in `src/story_audiobook/web/static/components/` (served publicly under `/assets/components/`), while Studio's React 19 Shadow DOM adapters, feedback bridge, gallery view, and deferred Sakuga runtime bridge live in `frontend/src/shared/sakuga/` and ship inside the single prebuilt `/assets/studio-react.js` bundle.
- Plain flat appearance at rest with `0` idle canvases and `0` idle RAF loops; reactive spring physics and crisp cel-shaded canvas reactions on real user interactions and milestones (import/append success, first `playing` per track, Phase 5 / full 5-phase completion).
- Full `prefers-reduced-motion: reduce` opt-out removes canvas effects while keeping all state updates and controls instant.
- `<sakuga-select>` keeps a real native `<select>` as the single source of semantics, keyboard/pointer interaction, `FormData`, reset, and disabled propagation; progressive `@supports (appearance: base-select)` styles both closed trigger and top-layer `::picker(select)` / `::picker-icon` / `option::checkmark` surfaces (rounded Nunito, ink/violet border, compact hard lavender offset shadow, single chevron, pale selected row) while falling back cleanly to the styled closed control plus native OS menu on unsupported engines.
