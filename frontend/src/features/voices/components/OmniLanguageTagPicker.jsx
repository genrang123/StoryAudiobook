import React from "react";
import {
  CANONICAL_EDITION_LANGUAGES,
  formatEditionLanguageLabel,
} from "../../../i18n/languages.js";

const { useId } = React;

function OmniLanguageTagOption({
  code,
  label,
  selected,
  disabled,
  annotateI18n = false,
  onToggle,
}) {
  const optionClass = [
    "omni-lang-tag-option",
    selected ? "is-checked" : "",
    disabled ? "is-disabled" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <label className={optionClass} data-lang={code}>
      <input
        type="checkbox"
        className="omni-lang-tag-checkbox"
        value={code}
        checked={Boolean(selected)}
        disabled={Boolean(disabled)}
        onChange={(event) => {
          if (typeof onToggle === "function") {
            onToggle(code, Boolean(event.target.checked));
          }
        }}
      />
      <span className="omni-lang-tag-text" data-i18n={annotateI18n ? "" : undefined}>
        {label}
      </span>
    </label>
  );
}

/**
 * Shared accessible multi-language tag picker for OmniVoice single add/edit
 * (`#omni-supported-languages`) and per-speaker batch cards (`[data-omni-batch-languages]`).
 */
export function OmniLanguageTagPicker({
  id = "",
  dataBatchLanguages = false,
  compact = false,
  className = "",
  label = "",
  groupAriaLabel = "",
  badgeText = "",
  badgeRequired = false,
  hint = "",
  selectedLanguages = [],
  disabled = false,
  annotateI18n = false,
  t = null,
  locale = "",
  onToggleLanguage,
}) {
  const reactId = useId();
  const labelId = id ? `${id}-label` : `omni-lang-label-${reactId}`;
  const hintId = hint ? (id ? `${id}-hint` : `omni-lang-hint-${reactId}`) : undefined;
  const selectedSet = new Set(Array.isArray(selectedLanguages) ? selectedLanguages : []);

  const containerClass = [
    "omni-lang-picker",
    compact ? "is-compact" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div
      id={id || undefined}
      data-omni-batch-languages={dataBatchLanguages ? "1" : undefined}
      className={containerClass}
      role="group"
      aria-labelledby={label ? labelId : undefined}
      aria-label={!label && groupAriaLabel ? groupAriaLabel : undefined}
      aria-describedby={hintId}
    >
      {label || badgeText ? (
        <div className="omni-lang-picker-head">
          <div className="omni-lang-picker-title-group">
            {label ? (
              <span
                id={labelId}
                className="field-label omni-lang-picker-label"
                data-i18n={annotateI18n ? "" : undefined}
              >
                {label}
              </span>
            ) : null}
            {badgeText ? (
              <span
                className={badgeRequired ? "omni-field-badge is-required" : "omni-field-badge"}
                data-i18n={annotateI18n ? "" : undefined}
              >
                {badgeText}
              </span>
            ) : null}
          </div>
          {hint ? (
            <span
              id={hintId}
              className="field-hint omni-lang-picker-hint"
              data-i18n={annotateI18n ? "" : undefined}
            >
              {hint}
            </span>
          ) : null}
        </div>
      ) : null}

      <div className="omni-lang-tag-grid">
        {CANONICAL_EDITION_LANGUAGES.map((code) => (
          <OmniLanguageTagOption
            key={code}
            code={code}
            label={formatEditionLanguageLabel(code, { t, locale })}
            selected={selectedSet.has(code)}
            disabled={disabled}
            annotateI18n={annotateI18n}
            onToggle={onToggleLanguage}
          />
        ))}
      </div>
    </div>
  );
}
