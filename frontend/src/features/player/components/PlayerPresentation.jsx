import React from 'react';

export function PlayerTrackTitle({ text }) {
  return <React.Fragment>{text || ''}</React.Fragment>;
}

export function PlayerTrackBadge({ text }) {
  return <React.Fragment>{text || ''}</React.Fragment>;
}

export function PlayerTimeReadout({ currentClock, durationClock }) {
  return <React.Fragment>{`${currentClock || '00:00'} / ${durationClock || '00:00'}`}</React.Fragment>;
}

export function PlayerPlayPauseGlyphs({ isPlaying }) {
  const playing = Boolean(isPlaying);
  return (
    <React.Fragment>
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
        hidden={playing}
      >
        <polygon points="7,4.5 19.5,12 7,19.5" />
      </svg>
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
        hidden={!playing}
      >
        <line x1="8.5" y1="5.5" x2="8.5" y2="18.5" />
        <line x1="15.5" y1="5.5" x2="15.5" y2="18.5" />
      </svg>
    </React.Fragment>
  );
}
