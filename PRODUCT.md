# Product

<!-- impeccable:product-schema 1 -->

## Platform

Native Windows desktop application.

## Stack

Python 3.11+, PySide6 and PySide6-Fluent-Widgets. Local speech engines and FFmpeg generate audio; a configured chat API prepares the book and its Vietnamese translation.

## Users

- Readers who want to convert EPUB into audio with few actions. This is the first priority.
- Audiobook producers who review translations, character identities, address rules and voices before generating their final audio.

## Product purpose

Import a book, prepare its reading script and voices, generate chapter audio and export a listenable audiobook. Quick mode runs valid stages through to audio after an explicit start. Editing mode keeps human review between stages.

## Capabilities and constraints

EPUB/PDF import, multiple volumes, project versions, character and terminology editing, speaker/listener rules, local voice synthesis and API usage accounting already exist. Keep these capabilities and their data protections. Existing projects retain editing mode until the user selects Quick. Never resend uncertain requests automatically, bypass API consent, hide missing configuration, or mark old audio as current.

## Brand commitments

StoryAudiobook uses Vietnamese task labels and a warm audiobook studio/reader direction. The user approved separate Quick and Editing workflows and all five priority improvements from the screenshot critique.

## Evidence on hand

The ui-captures directory contains the original desktop captures and their coverage notes. These show one project and do not establish runtime speed or generated audio quality.

## Product principles

- Import directly and ask for only the choices needed to start.
- Preserve validated script and audio checks in both modes.
- Keep reading, editing and listening in the same workspace.
- Show generated files, current output and review approval as separate facts.
