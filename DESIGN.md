---
name: StoryAudiobook
description: Native Windows audiobook studio with Vietnamese reading and editing controls.
colors:
  bg: "#142322"
  sidebar: "#192B29"
  surface: "#203430"
  border: "#425650"
  text: "#F1E9D8"
  muted: "#B7C5B9"
  accent: "#D6AF6A"
  accent-hover: "#E8C88B"
  warning: "#E5BC76"
  success: "#9BCDAA"
  error: "#F1A398"
  disabled-text: "#8A9C90"
  disabled-bg: "#1B2B28"
  disabled-border: "#344640"
  hover-bg: "#2C433B"
  selection-bg: "#3D5040"
typography:
  heading:
    fontFamily: Segoe UI
    fontSize: "20px"
    fontWeight: 600
  body:
    fontFamily: Segoe UI
    fontSize: "13px"
  audio-title:
    fontFamily: Segoe UI
    fontSize: "14px"
    fontWeight: 600
rounded:
  small: "4px"
  control: "6px"
  group: "8px"
spacing:
  compact: "4px"
  heading: "6px"
  standard: "8px"
  content-gap: "10px"
  panel: "12px"
  content: "16px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
  button-standard:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "4px 12px"
  button-hover:
    backgroundColor: "{colors.hover-bg}"
    textColor: "{colors.text}"
  control-disabled:
    backgroundColor: "{colors.disabled-bg}"
    textColor: "{colors.disabled-text}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
  search:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.text}"
    height: "34px"
  navigation-selected:
    backgroundColor: "{colors.selection-bg}"
    textColor: "{colors.text}"
    rounded: "{rounded.control}"
    padding: "4px 10px"
  table-row:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.text}"
    height: "34px"
  group:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.text}"
    rounded: "{rounded.group}"
    padding: "14px 12px 12px 12px"
  transport:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.text}"
    padding: "10px 16px 12px 16px"
---

# Design System: StoryAudiobook

## Overview

**Creative North Star: "Warm audiobook studio and reader"**

A deep teal and charcoal workspace supports long reading sessions with parchment text and brass actions. Native Windows controls keep book import, Vietnamese editing and listening familiar. Quick and Editing share the same visual language.

**Key Characteristics:**

- Native Qt and Fluent controls with readable Vietnamese labels.
- Tonal panels, visible selection and restrained brass emphasis.
- Reading and listening in one workspace.

## Colors

Brass marks the primary action, selected stages and playback progress. Deep teal backgrounds separate the shell, sidebar and controls; parchment carries main text, while muted sage carries supporting labels. Hover and selected fills cover the item rather than changing text alone.

Warning, success and error colours accompany readable status text. Disabled controls use their own background, text and border tokens. The normative values above come from `src/story_audiobook/design.py`.

## Typography

Segoe UI is the application font. The body uses the shared pixel size; section headings and audio titles use the explicit QSS roles above. Fluent labels retain their library hierarchy. Wrap descriptions and errors, preserve Vietnamese diacritics and use sentence case. Do not introduce display fonts or a web font stack.

## Layout

The workspace uses a horizontal `QSplitter` with a sidebar of at least 225 Qt logical pixels and a flexible content column. Sidebar margins use the panel spacing token; content margins are 16 horizontally and 12 vertically, with the content-gap token between sections. A compact clickable stage strip sits below the header action; the reading/editor region takes remaining space. The audio transport sits beneath the workspace.

Below window height 740, the section list becomes a native combo box. Project title, chapter heading and duplicate version/address shortcuts hide; sidebar spacing changes from standard to compact. At height 740 and above, the expanded sidebar returns. Chapter search, chapter list and settings remain accessible; menus retain the hidden actions. This is desktop adaptation to available height, with no web or mobile breakpoint model.

The address inspector scrolls its fields independently. Save-listener, save-rule and translation actions sit in a fixed footer outside that scroll area. The dialog's cancel/finish row stays below its tabs. Keep action footers outside scrolling forms in future additions.

Keep long Vietnamese actions in a separate native toolbar row when they crowd selectors. The cast view places "Tự gán giọng", "AI đề xuất giọng" and "Giọng được phép dùng" on their own row so labels remain complete at 960×600; the cast table retains a minimum height of 80 Qt logical pixels.

## Elevation & Depth

The shared QSS uses tonal layering and thin borders for separation. It adds no custom drop shadows. Retain the native menu and dialog rendering rather than inventing floating web cards.

## Shapes

Controls, tables and navigation use the control radius; menus, tooltips and small stage indicators use the small radius. Group boxes use the group radius. Most borders are one logical pixel; button focus increases the border to two and reduces padding to preserve its footprint.

## Components

- **Buttons.** Use `PrimaryPushButton` for the current primary task and the configured brass Fluent theme. Keep its library states. Standard Qt buttons use the recorded fill and padding; hover lightens the fill, press uses the sidebar fill, and focus uses the light brass border. Destructive actions use the existing danger treatment and explicit Vietnamese labels.
- **Navigation and stages.** A selected section has a full selected fill, parchment text and a light brass outline. Native stage tabs use the same selected fill with a brass border. Keep keyboard navigation and the selected section synchronised with the compact combo box.
- **Inputs and tables.** Editable fields use the surface fill; read-only text uses the sidebar fill. Focus has a light brass border. Reuse search fields with accessible names and clear buttons. Shared tables use the recorded row height, hide row headers and avoid grid lines and alternating stripes.
- **Reader.** Keep source, editable translation and passage navigation in the reading workspace. Translation autosaves, supports Ctrl+S and native undo. Keep selected/omitted chapter scope, review approval and actual current audio visibly distinct.
- **Transport.** Use the existing QtMultimedia player with one active source. Show the audio title, play/pause, seek, elapsed/total time and rate selection. The seek track uses the border colour, progress uses brass, and its handle uses parchment with a light brass hover/focus state. Play and seek start disabled; missing or failed media shows a wrapped Vietnamese error. Space toggles playback only while focus is inside the player.
- **Dialogs.** Keep advanced settings collapsed until requested. Use native safe confirmations, readable Vietnamese errors and complete expandable details. Preserve focus, accessible names and native keyboard behaviour.

## Do's and Don'ts

- Do inherit the shared Qt palette, QSS helpers and installed Fluent controls for future additions.
- Do keep Vietnamese labels, diacritics, wrapped explanations and visible focus readable at compact desktop sizes.
- Do keep the primary action, chapter scope and real playback state clear.
- Don't replace native widgets with HTML facsimiles or add web/mobile breakpoints.
- Don't use colour alone to imply approval, audio availability or an error.
- Don't place save or finish actions inside a scrolling inspector.
