import React from 'react';

const { useRef } = React;

export function VoicesSingleVoicePanel({
  visible,
  title,
  hint,
  selectAriaLabel,
  candidates,
  emptyOptionText,
  selectedVoiceId,
  selectDisabled,
  previewDisabled,
  previewBtnLabel,
  applyDisabled,
  applyBtnLabel,
  statusText,
  statusTone,
  onSelectVoice,
  onPreview,
  onApply,
}) {
  const selectRef = useRef(null);
  const applyBtnRef = useRef(null);

  const resolveSelectedLabel = () => {
    const sel = selectRef.current;
    if (sel && sel.options && sel.selectedIndex >= 0) {
      return sel.options[sel.selectedIndex].textContent || selectedVoiceId;
    }
    const found = Array.isArray(candidates)
      ? candidates.find((c) => c.id === selectedVoiceId)
      : null;
    return found ? found.optionText : selectedVoiceId;
  };

  const statusClass = statusTone
    ? `pv-single-voice-status is-${statusTone}`
    : 'pv-single-voice-status';

  return (
    <div
      className="pv-single-voice-box"
      role="region"
      aria-label={title}
      hidden={!visible}
    >
      <div className="pv-single-voice-head">
        <h3 className="pv-single-voice-title">{title}</h3>
        <p className="pv-single-voice-hint">{hint}</p>
      </div>

      <div className="pv-single-voice-controls">
        <select
          ref={selectRef}
          className="pv-single-voice-select"
          aria-label={selectAriaLabel}
          value={selectedVoiceId}
          disabled={selectDisabled}
          onChange={(event) => {
            if (typeof onSelectVoice === 'function') {
              onSelectVoice(event.target.value || '');
            }
          }}
        >
          {!candidates || candidates.length === 0 ? (
            <option value="">{emptyOptionText}</option>
          ) : (
            candidates.map((candidate) => (
              <option key={candidate.id} value={candidate.id}>
                {candidate.optionText}
              </option>
            ))
          )}
        </select>

        <button
          type="button"
          className="pv-btn pv-single-preview-btn"
          data-pv-single-action="preview"
          disabled={previewDisabled}
          onClick={() => {
            if (typeof onPreview === 'function') {
              onPreview(selectedVoiceId, resolveSelectedLabel());
            }
          }}
        >
          {previewBtnLabel}
        </button>

        <button
          ref={applyBtnRef}
          type="button"
          className="pv-btn pv-single-apply-btn"
          data-pv-single-action="apply"
          disabled={applyDisabled}
          onClick={() => {
            if (typeof onApply === 'function') {
              onApply(selectedVoiceId, resolveSelectedLabel(), applyBtnRef.current);
            }
          }}
        >
          {applyBtnLabel}
        </button>
      </div>

      <p className={statusClass} role="status" hidden={!statusText}>
        {statusText}
      </p>
    </div>
  );
}
