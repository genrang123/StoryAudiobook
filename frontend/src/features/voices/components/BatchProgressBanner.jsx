import React from 'react';

export function BatchSummaryBar({ visible, pills }) {
  return (
    <div id="omni-batch-summary-bar" className="omni-batch-summary-bar" hidden={!visible}>
      <div id="omni-batch-summary-counts" className="omni-batch-summary-counts">
        {visible && Array.isArray(pills)
          ? pills.map((pill) => (
              <span key={pill.key} className={`omni-batch-stat-pill ${pill.cls}`}>
                {pill.text}
              </span>
            ))
          : null}
      </div>
    </div>
  );
}

export function BatchProgressBanner({
  progressVisible,
  progressAriaLabel,
  progressMax,
  progressValue,
  progressText,
  bannerVisible,
  bannerTone,
  bannerText,
}) {
  const tone = bannerTone || 'info';

  return (
    <React.Fragment>
      <div
        id="omni-batch-progress"
        className="omni-batch-progress"
        role="status"
        aria-live="polite"
        hidden={!progressVisible}
      >
        <progress
          id="omni-batch-progress-bar"
          className="omni-batch-progress-bar"
          max={progressMax}
          value={progressValue}
          aria-label={progressAriaLabel}
        />
        <span id="omni-batch-progress-text" className="omni-batch-progress-text">
          {progressVisible ? progressText : ''}
        </span>
      </div>

      <div
        id="omni-batch-feedback"
        className={
          bannerVisible
            ? `inline-feedback omni-batch-feedback tone-${tone}`
            : 'inline-feedback omni-batch-feedback'
        }
        role={bannerVisible && tone === 'error' ? 'alert' : 'status'}
        aria-live="polite"
        hidden={!bannerVisible}
      >
        {bannerVisible ? bannerText : ''}
      </div>
    </React.Fragment>
  );
}
