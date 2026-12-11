import React from 'react';
import { OmniLanguageTagPicker } from './OmniLanguageTagPicker.jsx';

const { useLayoutEffect, useRef } = React;

export function BatchReviewRow({
  id,
  name,
  included,
  saveState,
  eligible,
  visualClass,
  visualLabel,
  locked,
  maxNameChars,
  includeAriaLabel,
  nameAriaLabel,
  removeLabel,
  removeAriaLabel,
  sourceText,
  supportedLanguages,
  languageGroupLabel,
  languageBadgeText,
  languageGroupAriaLabel,
  emotionChips,
  messages,
  t,
  locale,
  onToggleIncluded,
  onRenameRow,
  onToggleRowLanguage,
  onRemoveRow,
}) {
  const checkboxRef = useRef(null);
  const nameInputRef = useRef(null);
  const callbacksRef = useRef({ onToggleIncluded, onRenameRow });
  callbacksRef.current = { onToggleIncluded, onRenameRow };

  useLayoutEffect(() => {
    const chk = checkboxRef.current;
    if (!chk) return;
    chk.checked = Boolean(included);
  }, [included]);

  useLayoutEffect(() => {
    const inp = nameInputRef.current;
    if (!inp) return;
    if (inp.value !== name) {
      inp.value = name;
    }
  }, [name]);

  useLayoutEffect(() => {
    const chk = checkboxRef.current;
    if (!chk) return undefined;
    const handleChange = () => {
      if (typeof callbacksRef.current.onToggleIncluded === 'function') {
        callbacksRef.current.onToggleIncluded(id, Boolean(chk.checked));
      }
    };
    chk.addEventListener('change', handleChange);
    return () => {
      chk.removeEventListener('change', handleChange);
    };
  }, [id]);

  useLayoutEffect(() => {
    const inp = nameInputRef.current;
    if (!inp) return undefined;
    const handleInput = () => {
      if (typeof callbacksRef.current.onRenameRow === 'function') {
        callbacksRef.current.onRenameRow(id, inp.value);
      }
    };
    inp.addEventListener('input', handleInput);
    return () => {
      inp.removeEventListener('input', handleInput);
    };
  }, [id]);

  const hasMessages = Array.isArray(messages) && messages.length > 0;

  return (
    <li
      className={`omni-batch-row ${visualClass}`}
      data-row-id={id}
      data-save-state={saveState}
      data-eligible={eligible ? 'true' : 'false'}
    >
      <div className="omni-batch-row-top">
        <label className="omni-batch-row-include">
          <input
            ref={checkboxRef}
            type="checkbox"
            className="omni-batch-row-checkbox"
            defaultChecked={Boolean(included)}
            disabled={Boolean(locked)}
            aria-label={includeAriaLabel}
          />
        </label>

        <div className="omni-batch-row-name-wrap">
          <input
            ref={nameInputRef}
            type="text"
            className="omni-batch-row-name"
            defaultValue={name}
            maxLength={maxNameChars}
            autoComplete="off"
            disabled={Boolean(locked || !included)}
            aria-label={nameAriaLabel}
          />
        </div>

        <div className="omni-batch-row-right">
          <span className={`omni-batch-status-badge ${visualClass}`}>
            {visualLabel}
          </span>
          <button
            type="button"
            className="omni-batch-remove-btn"
            disabled={Boolean(locked)}
            aria-label={removeAriaLabel}
            onClick={() => {
              if (typeof onRemoveRow === 'function') {
                onRemoveRow(id);
              }
            }}
          >
            {removeLabel}
          </button>
        </div>
      </div>

      <div className="omni-batch-row-meta">
        <span className="omni-batch-row-source">{sourceText}</span>
        <div className="omni-batch-row-emotions">
          {Array.isArray(emotionChips)
            ? emotionChips.map((chip) => (
                <span
                  key={chip.key}
                  className={chip.cls}
                  data-emotion={chip.emotion}
                  data-count={String(chip.count)}
                >
                  {chip.text}
                </span>
              ))
            : null}
        </div>
      </div>

      <OmniLanguageTagPicker
        dataBatchLanguages={true}
        compact={true}
        label={languageGroupLabel}
        groupAriaLabel={languageGroupAriaLabel}
        badgeText={languageBadgeText}
        badgeRequired={true}
        selectedLanguages={supportedLanguages}
        disabled={Boolean(locked)}
        t={t}
        locale={locale}
        onToggleLanguage={(langCode, nextChecked) => {
          if (typeof onToggleRowLanguage === 'function') {
            onToggleRowLanguage(id, langCode, nextChecked);
          }
        }}
      />

      <div className="omni-batch-row-messages" hidden={!hasMessages}>
        {hasMessages
          ? messages.map((msg) => (
              <p key={msg.key} className={`omni-batch-row-msg ${msg.cls}`}>
                {msg.text}
              </p>
            ))
          : null}
      </div>
    </li>
  );
}
