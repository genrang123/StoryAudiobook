import React from "react";

export function BrandBookIcon({ className, showPages = false }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">
      <path d="M2.5 5.2C2.5 4.2 3.3 3.5 4.3 3.5c2.6 0 5.1.7 6.9 2.1v13.8c-1.8-1.2-4.3-1.8-6.9-1.8-.9 0-1.8-.7-1.8-1.7V5.2Z" />
      <path d="M21.5 5.2c0-1-.8-1.7-1.8-1.7-2.6 0-5.1.7-6.9 2.1v13.8c1.8-1.2 4.3-1.8 6.9-1.8.9 0 1.8-.7 1.8-1.7V5.2Z" />
      {showPages ? (
        <path
          d="M1.5 7.4v9.6c0 1 .7 1.8 1.7 1.9 2.8.1 5.4.8 7.5 2.1h2.6c2.1-1.3 4.7-2 7.5-2.1 1-.1 1.7-.9 1.7-1.9V7.4h-1.2v9.2c0 .6-.4 1.1-1 1.1-2.7.1-5.3.7-7.4 1.9h-1.8c-2.1-1.2-4.7-1.8-7.4-1.9-.6 0-1-.5-1-1.1V7.4H1.5Z"
          opacity="0.65"
        />
      ) : null}
    </svg>
  );
}

export function PlusIcon({ size = 20 }) {
  if (size === 14) {
    return (
      <svg
        viewBox="0 0 16 16"
        width="14"
        height="14"
        aria-hidden="true"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.9"
        strokeLinecap="round"
      >
        <path d="M8 3.2v9.6M3.2 8h9.6" />
      </svg>
    );
  }
  return (
    <svg
      viewBox="0 0 20 20"
      width="20"
      height="20"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
    >
      <path d="M10 4v12M4 10h12" />
    </svg>
  );
}

export function SettingsGearIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  );
}

export function Seek15Icon({ direction }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {direction === "back" ? (
        <>
          <path d="M3 12a9 9 0 1 0 3-6.7L3 8" />
          <path d="M3 3v5h5" />
        </>
      ) : (
        <>
          <path d="M21 12a9 9 0 1 1-3-6.7L21 8" />
          <path d="M21 3v5h-5" />
        </>
      )}
      <text x="12" y="15.2" textAnchor="middle" fontSize="7.2" fontWeight="700" fill="currentColor" stroke="none">
        15
      </text>
    </svg>
  );
}

export function PlayIcon() {
  return (
    <svg
      id="play-icon-svg"
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinejoin="round"
    >
      <polygon points="7,4.5 19.5,12 7,19.5" />
    </svg>
  );
}

export function PauseIcon() {
  return (
    <svg
      id="pause-icon-svg"
      viewBox="0 0 24 24"
      width="20"
      height="20"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      hidden
    >
      <line x1="8.5" y1="5.5" x2="8.5" y2="18.5" />
      <line x1="15.5" y1="5.5" x2="15.5" y2="18.5" />
    </svg>
  );
}

export function VolumeIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      width="16"
      height="16"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <polygon points="3.5,7.5 7,7.5 11,4 11,16 7,12.5 3.5,12.5" />
      <path d="M14 7.5a3.6 3.6 0 0 1 0 5" />
      <path d="M16.2 5.4a6.4 6.4 0 0 1 0 9.2" />
    </svg>
  );
}

export function DownloadIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      width="15"
      height="15"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M10 3v9.5" />
      <path d="m6.5 9.5 3.5 3.5 3.5-3.5" />
      <path d="M4 15.5h12" />
    </svg>
  );
}

export function FolderIcon() {
  return (
    <svg
      className="btn-icon-svg"
      viewBox="0 0 20 20"
      width="16"
      height="16"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M2.5 5.5A1.5 1.5 0 0 1 4 4h3.4l1.6 1.8H16a1.5 1.5 0 0 1 1.5 1.5v7.2A1.5 1.5 0 0 1 16 16H4a1.5 1.5 0 0 1-1.5-1.5v-9Z" />
    </svg>
  );
}

export function UploadFileIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="28"
      height="28"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
      <path d="M14 2v6h6" />
      <path d="M12 18v-6" />
      <path d="m9 15 3-3 3 3" />
    </svg>
  );
}

export function BackChevronIcon() {
  return (
    <svg
      className="settings-back-icon"
      viewBox="0 0 20 20"
      width="16"
      height="16"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M12.5 4.5 7 10l5.5 5.5" />
    </svg>
  );
}
