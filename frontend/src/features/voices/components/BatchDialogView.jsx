import React from 'react';
import { BatchReviewRow } from './BatchReviewRow.jsx';
import { BatchSummaryBar, BatchProgressBanner } from './BatchProgressBanner.jsx';

const { useLayoutEffect, useRef } = React;

function BatchSakugaButton({
  wrapId,
  wrapClass,
  wrapHidden,
  variant,
  size,
  buttonId,
  buttonType,
  buttonRef,
  disabled,
  label,
  onClick,
}) {
  const wrapRef = useRef(null);
  const localBtnRef = useRef(null);
  const resolvedBtnRef = buttonRef || localBtnRef;

  useLayoutEffect(() => {
    const wrap = wrapRef.current;
    const btn = resolvedBtnRef.current;
    if (wrap) {
      wrap.hidden = Boolean(wrapHidden);
      wrap.disabled = Boolean(disabled);
    }
    if (btn) {
      btn.disabled = Boolean(disabled);
    }
  }, [wrapHidden, disabled, resolvedBtnRef]);

  return (
    <sakuga-studio-button
      ref={wrapRef}
      id={wrapId || undefined}
      class={wrapClass || undefined}
      variant={variant || 'secondary'}
      size={size || undefined}
      sfx="none"
    >
      <button
        ref={resolvedBtnRef}
        id={buttonId}
        type={buttonType || 'button'}
        disabled={Boolean(disabled)}
        onClick={onClick}
      >
        {label}
      </button>
    </sakuga-studio-button>
  );
}

export function BatchDialogView({
  busy,
  audioAccept,
  dirSupported,
  defaultExamplesOpen,
  chrome,
  summaryPills,
  rows,
  progress,
  banner,
  footer,
  t,
  locale,
  onFilesPicked,
  onDirPicked,
  onClearList,
  onToggleIncluded,
  onRenameRow,
  onToggleRowLanguage,
  onRemoveRow,
  onSubmit,
  onCancel,
  onRegisterRefs,
}) {
  const detailsRef = useRef(null);
  const filesInputRef = useRef(null);
  const dirInputRef = useRef(null);
  const pickFilesBtnRef = useRef(null);
  const reviewListRef = useRef(null);
  const cancelBtnRef = useRef(null);
  const submitBtnRef = useRef(null);

  const callbacksRef = useRef({ onFilesPicked, onDirPicked });
  callbacksRef.current = { onFilesPicked, onDirPicked };

  useLayoutEffect(() => {
    if (detailsRef.current) {
      detailsRef.current.open = Boolean(defaultExamplesOpen);
    }
  }, []);

  useLayoutEffect(() => {
    const dirInput = dirInputRef.current;
    if (dirInput) {
      dirInput.setAttribute('webkitdirectory', '');
      dirInput.setAttribute('directory', '');
    }
  }, []);

  useLayoutEffect(() => {
    const filesInput = filesInputRef.current;
    if (!filesInput) return undefined;
    const handleChange = () => {
      const picked = filesInput.files ? Array.from(filesInput.files) : [];
      try {
        filesInput.value = '';
      } catch (_err) {
        // Ignore read-only stub.
      }
      if (typeof callbacksRef.current.onFilesPicked === 'function') {
        callbacksRef.current.onFilesPicked(picked);
      }
    };
    filesInput.addEventListener('change', handleChange);
    return () => {
      filesInput.removeEventListener('change', handleChange);
    };
  }, []);

  useLayoutEffect(() => {
    const dirInput = dirInputRef.current;
    if (!dirInput) return undefined;
    const handleChange = () => {
      const picked = dirInput.files ? Array.from(dirInput.files) : [];
      try {
        dirInput.value = '';
      } catch (_err) {
        // Ignore read-only stub.
      }
      if (typeof callbacksRef.current.onDirPicked === 'function') {
        callbacksRef.current.onDirPicked(picked);
      }
    };
    dirInput.addEventListener('change', handleChange);
    return () => {
      dirInput.removeEventListener('change', handleChange);
    };
  }, []);

  useLayoutEffect(() => {
    if (typeof onRegisterRefs !== 'function') return undefined;
    onRegisterRefs({
      filesInput: filesInputRef.current,
      dirInput: dirInputRef.current,
      pickFilesBtn: pickFilesBtnRef.current,
      reviewList: reviewListRef.current,
      cancelBtn: cancelBtnRef.current,
      submitBtn: submitBtnRef.current,
    });
    return () => {
      onRegisterRefs(null);
    };
  }, [onRegisterRefs]);

  const hasRows = Array.isArray(rows) && rows.length > 0;

  return (
    <form
      id="omni-batch-voice-form"
      className="modal-form"
      noValidate
      aria-busy={busy ? 'true' : 'false'}
      onSubmit={(event) => {
        if (event && typeof event.preventDefault === 'function') {
          event.preventDefault();
        }
        if (typeof onSubmit === 'function') {
          onSubmit(event);
        }
      }}
    >
      <header className="modal-header">
        <h2 id="omni-batch-title" className="modal-title">
          {chrome.title}
        </h2>
        <p id="omni-batch-desc" className="modal-subtitle">
          {chrome.desc}
        </p>
      </header>

      <div className="modal-body">
        <section id="omni-batch-guide" className="omni-batch-guide">
          <ol className="omni-batch-guide-steps">
            <li>{chrome.step1}</li>
            <li>{chrome.step2}</li>
            <li>{chrome.step3}</li>
          </ol>

          <details
            ref={detailsRef}
            id="omni-batch-example-details"
            className="omni-batch-example-details"
          >
            <summary className="omni-batch-example-summary">
              {chrome.exampleSummary}
            </summary>
            <div className="omni-batch-example-grid">
              <div className="omni-batch-example-card">
                <span className="omni-batch-example-title">{chrome.flatTitle}</span>
                <pre className="omni-batch-example-code">{chrome.flatCode}</pre>
              </div>
              <div className="omni-batch-example-card">
                <span className="omni-batch-example-title">{chrome.dirTitle}</span>
                <pre className="omni-batch-example-code">{chrome.dirCode}</pre>
              </div>
            </div>
          </details>
        </section>

        <input
          ref={filesInputRef}
          id="omni-batch-files-input"
          type="file"
          multiple
          accept={audioAccept}
          hidden
        />
        <input
          ref={dirInputRef}
          id="omni-batch-dir-input"
          type="file"
          multiple
          hidden
        />

        <div className="omni-batch-picker-bar">
          <div className="omni-batch-picker-actions">
            <BatchSakugaButton
              variant="secondary"
              size="sm"
              buttonId="omni-batch-pick-files-btn"
              buttonRef={pickFilesBtnRef}
              disabled={busy}
              label={chrome.pickFilesLabel}
              onClick={() => {
                if (!busy && filesInputRef.current) {
                  filesInputRef.current.click();
                }
              }}
            />

            <BatchSakugaButton
              wrapId="omni-batch-pick-dir-wrap"
              wrapHidden={!dirSupported}
              variant="secondary"
              size="sm"
              buttonId="omni-batch-pick-dir-btn"
              disabled={busy || !dirSupported}
              label={chrome.pickDirLabel}
              onClick={() => {
                if (!busy && dirSupported && dirInputRef.current) {
                  dirInputRef.current.click();
                }
              }}
            />
          </div>

          <BatchSakugaButton
            wrapId="omni-batch-clear-wrap"
            wrapClass="omni-batch-clear-wrap"
            wrapHidden={!hasRows}
            variant="secondary"
            size="sm"
            buttonId="omni-batch-clear-btn"
            disabled={busy}
            label={chrome.clearLabel}
            onClick={() => {
              if (!busy && typeof onClearList === 'function') {
                onClearList();
              }
            }}
          />
        </div>

        <p
          id="omni-batch-dir-fallback-note"
          className="omni-batch-dir-fallback-note"
          hidden={Boolean(dirSupported)}
        >
          {chrome.dirFallbackNote}
        </p>

        <BatchSummaryBar visible={hasRows} pills={summaryPills} />

        <div
          id="omni-batch-review-empty"
          className="omni-batch-review-empty"
          hidden={hasRows}
        >
          {chrome.reviewEmpty}
        </div>

        <ul
          ref={reviewListRef}
          id="omni-batch-review-list"
          className="omni-batch-review-list"
          role="list"
          aria-label={chrome.reviewListAriaLabel}
          hidden={!hasRows}
        >
          {hasRows
            ? rows.map((row) => (
                <BatchReviewRow
                  key={row.id}
                  {...row}
                  t={t}
                  locale={locale}
                  onToggleIncluded={onToggleIncluded}
                  onRenameRow={onRenameRow}
                  onToggleRowLanguage={onToggleRowLanguage}
                  onRemoveRow={onRemoveRow}
                />
              ))
            : null}
        </ul>

        <BatchProgressBanner
          progressVisible={progress.visible}
          progressAriaLabel={chrome.progressAriaLabel}
          progressMax={progress.max}
          progressValue={progress.value}
          progressText={progress.text}
          bannerVisible={banner.visible}
          bannerTone={banner.tone}
          bannerText={banner.text}
        />
      </div>

      <footer className="modal-footer">
        <span id="omni-batch-footer-meta" className="omni-batch-footer-meta">
          {footer.metaText}
        </span>
        <div className="omni-batch-footer-actions">
          <BatchSakugaButton
            variant="secondary"
            buttonId="omni-batch-cancel-btn"
            buttonRef={cancelBtnRef}
            disabled={footer.cancelDisabled}
            label={footer.cancelLabel}
            onClick={() => {
              if (!busy && typeof onCancel === 'function') {
                onCancel();
              }
            }}
          />
          <BatchSakugaButton
            variant="primary"
            buttonId="omni-batch-submit-btn"
            buttonType="submit"
            buttonRef={submitBtnRef}
            disabled={footer.submitDisabled}
            label={footer.submitLabel}
          />
        </div>
      </footer>
    </form>
  );
}
