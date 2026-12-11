import React from "react";

export function TranslationMessageView({ text, tone, retry, retryLabel, onRetry }) {
  const isError = tone === "error";
  return (
    <div className="pt-shell">
      <div
        className={tone ? `pt-message is-${tone}` : "pt-message"}
        role={isError ? "alert" : "status"}
        aria-live={isError ? undefined : "polite"}
      >
        <p className="pt-message-text">{text}</p>
        {retry ? (
          <sakuga-action variant="secondary" size="sm">
            <button
              type="button"
              className="pt-btn"
              onClick={() => {
                if (typeof onRetry === "function") onRetry();
              }}
            >
              {retryLabel}
            </button>
          </sakuga-action>
        ) : null}
      </div>
    </div>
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

const TranslationRow = React.memo(function TranslationRow({
  row,
  rowKey,
  ordinal,
  spanId,
  hasSpanId,
  status,
  cellStatus,
  speaker,
  srcLang,
  tgtLang,
  placeholderLang,
  targetText,
  hasFresh,
  placeholderText,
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
  rowError,
  labels,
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
    if (typeof onSave === "function") onSave(row, currentValue);
  };

  const handlePreview = () => {
    const currentValue = isEditing && textareaRef.current ? textareaRef.current.value : undefined;
    if (typeof onPreview === "function") onPreview(row, currentValue);
  };

  return (
    <article
      className={`pt-row is-${status}`}
      role="listitem"
      data-ordinal={String(ordinal)}
      data-row-key={rowKey}
      data-translation-status={status}
      data-span-id={hasSpanId ? String(spanId) : undefined}
    >
      {speaker ? <div className="pt-row-speaker">{speaker}</div> : null}

      <div className="pt-row-grid">
        <div className="pt-cell pt-cell-source">
          <span className="sr-only">{labels.sourcePrefix}</span>
          <p className="pt-text pt-source" lang={srcLang} dir="auto">
            {(row && row.source_text) || ""}
          </p>
        </div>

        <div className={`pt-cell pt-cell-translation is-${cellStatus}`}>
          <span className="sr-only">{labels.translationPrefix}</span>

          {isEditing ? (
            <div className="pt-edit-box" key={`edit-${String(spanId)}`}>
              <textarea
                ref={textareaRef}
                className="pt-edit-textarea"
                rows={3}
                defaultValue={editingDraft}
                disabled={isSaving}
                lang={tgtLang}
                dir="auto"
                aria-label={labels.editAriaLabel}
              />
              <div className="pt-edit-actions">
                <button
                  type="button"
                  className="pt-sentence-btn is-primary"
                  data-pt-sentence-action="save"
                  disabled={isSaving}
                  onClick={handleSave}
                >
                  {isSaving ? labels.saving : labels.save}
                </button>
                <button
                  type="button"
                  className="pt-sentence-btn"
                  data-pt-sentence-action="preview"
                  disabled={isSaving}
                  onClick={handlePreview}
                >
                  {isPreviewing ? labels.stopPreview : labels.previewDraft}
                </button>
                <button
                  type="button"
                  className="pt-sentence-btn"
                  data-pt-sentence-action="cancel"
                  disabled={isSaving}
                  onClick={() => {
                    if (typeof onCancelEdit === "function") onCancelEdit(spanId);
                  }}
                >
                  {labels.cancel}
                </button>
              </div>
            </div>
          ) : hasFresh ? (
            <p className="pt-text pt-target" lang={tgtLang} dir="auto">
              {targetText}
            </p>
          ) : (
            <p className={`pt-placeholder is-${status}`} lang={placeholderLang}>
              {placeholderText}
            </p>
          )}

          {needsReview && !isEditing ? (
            <div className="pt-review-box" role="status">
              <p className="pt-review-note">{labels.reviewNote}</p>
              {candidate ? (
                <p className="pt-review-candidate" lang={tgtLang} dir="auto">
                  {renderCandidateLabel(candidateLabel, candidate)}
                </p>
              ) : null}
              <div className="pt-review-actions">
                <button
                  type="button"
                  className="pt-sentence-btn is-primary"
                  data-pt-sentence-action="keep"
                  disabled={isSaving}
                  onClick={() => {
                    if (typeof onKeep === "function") onKeep(row);
                  }}
                >
                  {labels.keepEdit}
                </button>
                <button
                  type="button"
                  className="pt-sentence-btn"
                  data-pt-sentence-action="generated"
                  disabled={isSaving}
                  onClick={() => {
                    if (typeof onAcceptGenerated === "function") onAcceptGenerated(row);
                  }}
                >
                  {labels.acceptGenerated}
                </button>
              </div>
            </div>
          ) : null}

          {editable && !isEditing ? (
            <div className="pt-row-actions">
              {needsReview ? (
                <span className="pt-status-chip is-review">{labels.needsReviewChip}</span>
              ) : edited ? (
                <span className="pt-status-chip is-edited">{labels.editedChip}</span>
              ) : null}
              {audioRebuild ? (
                <span className="pt-status-chip is-rebuild">{labels.rebuildChip}</span>
              ) : null}
              <button
                type="button"
                className="pt-sentence-btn"
                data-pt-sentence-action="edit"
                disabled={isSaving}
                onClick={() => {
                  if (typeof onStartEdit === "function") onStartEdit(row, targetText);
                }}
              >
                {labels.edit}
              </button>
              {hasFresh ? (
                <button
                  type="button"
                  className="pt-sentence-btn"
                  data-pt-sentence-action="preview"
                  disabled={isSaving}
                  onClick={handlePreview}
                >
                  {isPreviewing
                    ? (previewStatus === "loading" ? labels.previewLoading : labels.stopPreview)
                    : labels.preview}
                </button>
              ) : null}
            </div>
          ) : null}

          {rowError ? (
            <p className="pt-row-error" role="alert">
              {rowError}
            </p>
          ) : null}
        </div>
      </div>
    </article>
  );
});

export function TranslationCompareView({
  projectId,
  chapterId,
  runNumber,
  sourceMode,
  translationState,
  currentPage,
  totalPages,
  note,
  isEmpty,
  emptyText,
  sourceColTitle,
  sourceLangLabel,
  targetColTitle,
  targetLangLabel,
  metaText,
  listAriaLabel,
  rows,
  pagerAriaLabel,
  prevLabel,
  nextLabel,
  pagerStatusText,
  labels,
  handlers,
}) {
  return (
    <div
      className="pt-shell"
      data-project-id={projectId}
      data-chapter-id={chapterId}
      data-run-number={runNumber}
      data-source-mode={sourceMode}
      data-translation-state={translationState}
      data-page={String(currentPage)}
      data-total-pages={String(totalPages)}
    >
      {note ? (
        <p className={`pt-note is-${note.tone}`} role="status" aria-live="polite">
          {note.text}
        </p>
      ) : null}

      {isEmpty ? (
        <div className="pt-message">{emptyText}</div>
      ) : (
        <>
          <div className="pt-head">
            <div className="pt-columns-head" aria-hidden="true">
              <div className="pt-col-head">
                <span className="pt-col-title">{sourceColTitle}</span>
                {sourceLangLabel ? <span className="pt-lang-tag">{sourceLangLabel}</span> : null}
              </div>
              <div className="pt-col-head">
                <span className="pt-col-title">{targetColTitle}</span>
                {targetLangLabel ? <span className="pt-lang-tag">{targetLangLabel}</span> : null}
              </div>
            </div>
            <div className="pt-meta" aria-live="polite">
              {metaText}
            </div>
          </div>

          <div className="pt-rows" role="list" aria-label={listAriaLabel}>
            {rows.map((item) => (
              <TranslationRow
                key={item.rowKey}
                row={item.row}
                rowKey={item.rowKey}
                ordinal={item.ordinal}
                spanId={item.spanId}
                hasSpanId={item.hasSpanId}
                status={item.status}
                cellStatus={item.cellStatus}
                speaker={item.speaker}
                srcLang={item.srcLang}
                tgtLang={item.tgtLang}
                placeholderLang={item.placeholderLang}
                targetText={item.targetText}
                hasFresh={item.hasFresh}
                placeholderText={item.placeholderText}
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
                rowError={item.rowError}
                labels={labels}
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

          {totalPages > 1 ? (
            <nav className="pt-pager" aria-label={pagerAriaLabel}>
              <sakuga-action variant="secondary" size="sm">
                <button
                  type="button"
                  className="pt-btn"
                  data-pt-action="prev"
                  disabled={currentPage <= 0}
                  onClick={handlers.onPrevPage}
                >
                  {prevLabel}
                </button>
              </sakuga-action>
              <span className="pt-pager-status">{pagerStatusText}</span>
              <sakuga-action variant="secondary" size="sm">
                <button
                  type="button"
                  className="pt-btn"
                  data-pt-action="next"
                  disabled={currentPage + 1 >= totalPages}
                  onClick={handlers.onNextPage}
                >
                  {nextLabel}
                </button>
              </sakuga-action>
            </nav>
          ) : null}
        </>
      )}
    </div>
  );
}
