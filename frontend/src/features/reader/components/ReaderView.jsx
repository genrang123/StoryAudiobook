import React from "react";

function isActionDisabled(el) {
  return Boolean(
    el && (
      el.disabled ||
      (typeof el.hasAttribute === "function" && el.hasAttribute("disabled")) ||
      (typeof el.getAttribute === "function" && el.getAttribute("aria-disabled") === "true")
    ),
  );
}

function ReaderActionButton({ label, className, variant, useSakugaHost, onClick }) {
  const handleClick = (ev) => {
    if (isActionDisabled(ev.currentTarget)) return;
    if (typeof onClick === "function") onClick(ev);
  };

  if (useSakugaHost) {
    const hostProps = {
      onClick: handleClick,
    };
    if (className) {
      hostProps.className = className;
    }
    if (variant === "secondary") {
      hostProps.variant = "secondary";
    }
    return React.createElement("sakuga-button", hostProps, label);
  }

  return (
    <button
      type="button"
      className={className}
      onClick={handleClick}
    >
      {label}
    </button>
  );
}

export function ReaderBlockerBar({ message, actionLabel, useSakugaHost, onRepair }) {
  return (
    <>
      <div className="reader-blocker-copy">{message}</div>
      <ReaderActionButton
        label={actionLabel}
        className="reader-blocker-btn"
        variant="secondary"
        useSakugaHost={useSakugaHost}
        onClick={onRepair}
      />
    </>
  );
}

export function ReaderEmptyState({ title, copy, actionLabel, useSakugaHost, onAction }) {
  return (
    <>
      <svg
        viewBox="0 0 24 24"
        width="34"
        height="34"
        aria-hidden="true"
        className="reader-empty-icon"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5z" />
        <path d="M4 5.5v16" />
        <path d="M9 8h7M9 12h5" />
      </svg>
      <h2 className="reader-empty-title">{title}</h2>
      <p className="reader-empty-copy">{copy}</p>
      {actionLabel && typeof onAction === "function" ? (
        <div className="reader-empty-actions">
          <ReaderActionButton
            label={actionLabel}
            className="reader-empty-action-btn"
            variant="primary"
            useSakugaHost={useSakugaHost}
            onClick={onAction}
          />
        </div>
      ) : null}
    </>
  );
}

function renderCandidateLabel(candidateLabel, candidate) {
  if (typeof candidateLabel !== "string" || typeof candidate !== "string" || !candidate) {
    return candidateLabel;
  }
  const idx = candidateLabel.indexOf(candidate);
  if (idx === -1 || (idx === 0 && candidateLabel.length === candidate.length)) {
    return candidateLabel;
  }
  return (
    <>
      {candidateLabel.slice(0, idx)}
      <bdi dir="auto">{candidate}</bdi>
      {candidateLabel.slice(idx + candidate.length)}
    </>
  );
}

const ReaderCard = React.memo(function ReaderCard({
  card,
  spanId,
  ordinal,
  isActiveCue,
  playAriaLabel,
  playDisabled,
  playTitle,
  speakerText,
  textLang,
  isEditing,
  editingDraft,
  isSaving,
  needsReview,
  edited,
  editable,
  audioRebuild,
  candidate,
  candidateLabel,
  isPreviewing,
  previewStatus,
  cardError,
  labels,
  onPlay,
  onStartEdit,
  onDraftChange,
  onSave,
  onCancelEdit,
  onPreview,
  onKeep,
  onAcceptGenerated,
}) {
  const textareaRef = React.useRef(null);
  const draftCallbackRef = React.useRef(onDraftChange);
  draftCallbackRef.current = onDraftChange;

  React.useEffect(() => {
    if (!isEditing) return undefined;
    const el = textareaRef.current;
    if (!el || typeof el.addEventListener !== "function") return undefined;
    const handleNativeInput = () => {
      if (typeof draftCallbackRef.current === "function") {
        draftCallbackRef.current(spanId, el.value);
      }
    };
    el.addEventListener("input", handleNativeInput);
    return () => {
      if (typeof el.removeEventListener === "function") {
        el.removeEventListener("input", handleNativeInput);
      }
    };
  }, [isEditing, spanId]);

  const handleSave = () => {
    const currentValue = textareaRef.current ? textareaRef.current.value : editingDraft;
    if (typeof onSave === "function") onSave(card, currentValue);
  };

  const handlePreview = () => {
    const currentValue = isEditing && textareaRef.current ? textareaRef.current.value : undefined;
    if (typeof onPreview === "function") onPreview(card, currentValue);
  };

  return (
    <article
      className={isActiveCue ? "reader-card is-active-cue" : "reader-card"}
      data-span-id={String(spanId)}
      data-ordinal={String(ordinal)}
    >
      <div className="reader-card-head">
        <sakuga-action className="card-play-action" variant="ghost" size="xs">
          <button
            type="button"
            className="card-play-btn"
            aria-label={playAriaLabel}
            disabled={playDisabled}
            title={playTitle}
            onClick={() => {
              if (typeof onPlay === "function") onPlay(card);
            }}
          >
            <svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true" fill="currentColor">
              <polygon points="2.5,1.5 10.5,6 2.5,10.5" />
            </svg>
          </button>
        </sakuga-action>
        <span className="speaker-pill">
          <span className="speaker-pill-text">{speakerText}</span>
        </span>
      </div>

      {isEditing ? (
        <div className="reader-edit-box" key={`edit-${String(spanId)}`}>
          <textarea
            ref={textareaRef}
            className="reader-edit-textarea"
            rows={3}
            defaultValue={editingDraft}
            disabled={isSaving}
            lang={textLang || undefined}
            dir="auto"
            aria-label={labels.editAriaLabel}
          />
          <div className="reader-edit-actions">
            <button
              type="button"
              className="reader-sentence-btn is-primary"
              data-reader-sentence-action="save"
              disabled={isSaving}
              onClick={handleSave}
            >
              {isSaving ? labels.saving : labels.save}
            </button>
            <button
              type="button"
              className="reader-sentence-btn"
              data-reader-sentence-action="preview"
              disabled={isSaving}
              onClick={handlePreview}
            >
              {isPreviewing ? labels.stopPreview : labels.previewDraft}
            </button>
            <button
              type="button"
              className="reader-sentence-btn"
              data-reader-sentence-action="cancel"
              disabled={isSaving}
              onClick={() => {
                if (typeof onCancelEdit === "function") onCancelEdit(spanId);
              }}
            >
              {labels.cancel}
            </button>
          </div>
        </div>
      ) : (
        <p className="reader-card-text" lang={textLang || undefined} dir="auto">
          {card.text || ""}
        </p>
      )}

      {needsReview && !isEditing ? (
        <div className="reader-review-box" role="status">
          <p className="reader-review-note">{labels.reviewNote}</p>
          {candidate ? (
            <p className="reader-review-candidate" lang={textLang || undefined} dir="auto">
              {renderCandidateLabel(candidateLabel, candidate)}
            </p>
          ) : null}
          <div className="reader-review-actions">
            <button
              type="button"
              className="reader-sentence-btn is-primary"
              data-reader-sentence-action="keep"
              disabled={isSaving}
              onClick={() => {
                if (typeof onKeep === "function") onKeep(card);
              }}
            >
              {labels.keepEdit}
            </button>
            <button
              type="button"
              className="reader-sentence-btn"
              data-reader-sentence-action="generated"
              disabled={isSaving}
              onClick={() => {
                if (typeof onAcceptGenerated === "function") onAcceptGenerated(card);
              }}
            >
              {labels.acceptGenerated}
            </button>
          </div>
        </div>
      ) : null}

      {editable && !isEditing ? (
        <div className="reader-card-footer">
          {needsReview ? (
            <span className="reader-status-chip is-review">{labels.needsReviewChip}</span>
          ) : edited ? (
            <span className="reader-status-chip is-edited">{labels.editedChip}</span>
          ) : null}
          {audioRebuild ? (
            <span className="reader-status-chip is-rebuild">{labels.rebuildChip}</span>
          ) : null}
          <button
            type="button"
            className="reader-sentence-btn"
            data-reader-sentence-action="edit"
            disabled={isSaving}
            onClick={() => {
              if (typeof onStartEdit === "function") onStartEdit(card);
            }}
          >
            {labels.edit}
          </button>
          <button
            type="button"
            className="reader-sentence-btn"
            data-reader-sentence-action="preview"
            disabled={isSaving}
            onClick={handlePreview}
          >
            {isPreviewing
              ? (previewStatus === "loading" ? labels.previewLoading : labels.stopPreview)
              : labels.preview}
          </button>
        </div>
      ) : null}

      {cardError ? (
        <p className="reader-card-error" role="alert">
          {cardError}
        </p>
      ) : null}
    </article>
  );
});

export function ReaderCardsWindow({ pages, labels, handlers }) {
  return (
    <>
      {pages.map((page) => (
        <div
          key={page.pageIndex}
          className="reader-page-group"
          data-page={String(page.pageIndex)}
        >
          {page.cards.map((item) => (
            <ReaderCard
              key={item.key}
              card={item.card}
              spanId={item.spanId}
              ordinal={item.ordinal}
              isActiveCue={item.isActiveCue}
              playAriaLabel={item.playAriaLabel}
              playDisabled={item.playDisabled}
              playTitle={item.playTitle}
              speakerText={item.speakerText}
              textLang={item.textLang}
              isEditing={item.isEditing}
              editingDraft={item.editingDraft}
              isSaving={item.isSaving}
              needsReview={item.needsReview}
              edited={item.edited}
              editable={item.editable}
              audioRebuild={item.audioRebuild}
              candidate={item.candidate}
              candidateLabel={item.candidateLabel}
              isPreviewing={item.isPreviewing}
              previewStatus={item.previewStatus}
              cardError={item.cardError}
              labels={labels}
              onPlay={handlers.onPlay}
              onStartEdit={handlers.onStartEdit}
              onDraftChange={handlers.onDraftChange}
              onSave={handlers.onSave}
              onCancelEdit={handlers.onCancelEdit}
              onPreview={handlers.onPreview}
              onKeep={handlers.onKeep}
              onAcceptGenerated={handlers.onAcceptGenerated}
            />
          ))}
        </div>
      ))}
    </>
  );
}
