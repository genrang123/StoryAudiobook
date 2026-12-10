import React from "react";
import { AvatarSvg } from "../../reader/avatars.js";

export function DialogVoiceCatalogOptions({ options = [] }) {
  return (
    <>
      {options.map((opt, index) => (
        <option
          key={`${opt.value || "__empty__"}-${index}`}
          value={opt.value}
          disabled={Boolean(opt.disabled)}
        >
          {opt.label}
        </option>
      ))}
    </>
  );
}

export function DialogVoiceRoleInfo({
  roleLabel = "",
  roleKey = "",
  avatarGender = "unknown",
  voiceText = "",
  voiceTone = "muted",
  traitsText = "",
}) {
  return (
    <>
      <span className="voice-dialog-avatar-slot" style={{ display: "contents" }}>
        <AvatarSvg
          name={roleLabel}
          gender={avatarGender}
          size={36}
          role={roleKey}
        />
      </span>
      <div className="voice-info">
        <div className="voice-name">{roleLabel}</div>
        <div className={`voice-assigned is-${voiceTone}`}>{voiceText}</div>
        {traitsText ? <div className="voice-desc">{traitsText}</div> : null}
      </div>
    </>
  );
}

export function DialogPrimaryNeutralOptions({ options = [] }) {
  return (
    <>
      {options.map((opt) => (
        <option key={opt.value} value={opt.value}>
          {opt.label}
        </option>
      ))}
    </>
  );
}
