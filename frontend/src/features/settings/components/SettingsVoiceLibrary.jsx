import React from "react";

export function SettingsVoiceCatalogList({
  engine = "",
  voices = [],
  selectedVoiceId = "",
  onSelectVoice,
}) {
  return (
    <>
      {voices.map((voice) => {
        const isSelected = Boolean(voice && voice.id === selectedVoiceId);
        return (
          <button
            key={`${engine}:${voice.id}`}
            type="button"
            className={isSelected ? "settings-voice-item is-selected" : "settings-voice-item"}
            role="option"
            data-voice-id={voice.id}
            aria-selected={isSelected ? "true" : "false"}
            tabIndex={isSelected ? 0 : -1}
            onClick={() => {
              if (typeof onSelectVoice === "function") {
                onSelectVoice(engine, voice.id);
              }
            }}
          >
            <span className="settings-voice-item-name">{voice.label || voice.id}</span>
            {Array.isArray(voice.languageTags) && voice.languageTags.length > 0 ? (
              <span className="settings-voice-item-meta">
                {voice.languageTags.map((tag) => (
                  <span
                    key={tag.code}
                    className="settings-voice-item-lang"
                    data-lang={tag.code}
                    title={tag.label || undefined}
                  >
                    {tag.code}
                  </span>
                ))}
              </span>
            ) : voice.language ? (
              <span className="settings-voice-item-meta">
                <span
                  className="settings-voice-item-lang"
                  title={voice.languageLabel || undefined}
                >
                  {voice.language}
                </span>
              </span>
            ) : null}
          </button>
        );
      })}
    </>
  );
}

export function SettingsVoiceLibraryState({
  message = "",
  showRetry = false,
  retryLabel = "",
  onRetry,
}) {
  return (
    <>
      <span className="settings-voice-library-state-text">{message}</span>
      {showRetry ? (
        <button
          id="settings-voice-library-retry-btn"
          type="button"
          className="settings-voice-retry-btn"
          onClick={() => {
            if (typeof onRetry === "function") onRetry();
          }}
        >
          {retryLabel}
        </button>
      ) : null}
    </>
  );
}

export function SettingsOmniDetailState({
  mode = "text",
  message = "",
  retryLabel = "",
  onRetry,
}) {
  if (mode === "error") {
    return (
      <>
        <span className="settings-voice-library-state-text">{message}</span>
        <button
          id="settings-omni-detail-retry-btn"
          type="button"
          className="settings-voice-retry-btn"
          onClick={() => {
            if (typeof onRetry === "function") onRetry();
          }}
        >
          {retryLabel}
        </button>
      </>
    );
  }
  return <>{message}</>;
}

export function SettingsOmniSampleChips({ chips = [] }) {
  return (
    <>
      {chips.map((chip) => (
        <span
          key={chip.emotion}
          className={`settings-omni-sample-chip ${chip.count > 0 ? "is-present" : "is-missing"}`}
          data-emotion={chip.emotion}
          data-count={String(chip.count)}
        >
          {chip.text}
        </span>
      ))}
    </>
  );
}

export function SettingsVoicePreviewAudio({
  audioUrl = "",
  ariaLabel = "",
  audioRef,
  onEnded,
  onError,
  onPlay,
  onPause,
}) {
  if (!audioUrl) return null;
  return (
    <audio
      ref={audioRef}
      id="settings-voice-preview-audio"
      className="settings-voice-preview-audio"
      controls
      src={audioUrl}
      aria-label={ariaLabel}
      onEnded={onEnded}
      onError={onError}
      onPlay={onPlay}
      onPause={onPause}
    />
  );
}
