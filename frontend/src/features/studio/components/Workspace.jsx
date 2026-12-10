import React from "react";

function handleVerticalChoiceKeyDown(event, containerSelector, itemSelector, onFocusNode) {
  if (
    !event ||
    (event.key !== "ArrowDown" &&
      event.key !== "ArrowUp" &&
      event.key !== "Home" &&
      event.key !== "End")
  ) {
    return false;
  }
  const current = event.currentTarget;
  const container =
    current && typeof current.closest === "function"
      ? current.closest(containerSelector)
      : null;
  if (!container || typeof container.querySelectorAll !== "function") return false;
  const items = Array.from(container.querySelectorAll(itemSelector)).filter(
    (el) => !el.disabled,
  );
  if (items.length < 2) return false;
  const idx = items.indexOf(current);
  if (idx < 0) return false;
  let nextIdx = idx;
  if (event.key === "ArrowDown") nextIdx = (idx + 1) % items.length;
  else if (event.key === "ArrowUp") nextIdx = (idx - 1 + items.length) % items.length;
  else if (event.key === "Home") nextIdx = 0;
  else if (event.key === "End") nextIdx = items.length - 1;
  if (nextIdx !== idx) {
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (typeof onFocusNode === "function") {
      onFocusNode(items[nextIdx]);
    } else if (items[nextIdx] && typeof items[nextIdx].focus === "function") {
      items[nextIdx].focus();
    }
    return true;
  }
  return false;
}

function ProjectDocIcon() {
  return (
    <svg
      viewBox="0 0 20 20"
      className="rail-project-icon"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M5.5 3.5h6.5l3 3v10a1 1 0 0 1-1 1h-8.5a1 1 0 0 1-1-1v-12a1 1 0 0 1 1-1z" />
      <path d="M7.5 10h5M7.5 13h3.5" />
    </svg>
  );
}

function ChapterPageIcon() {
  return (
    <svg
      viewBox="0 0 16 16"
      className="chapter-item-icon"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.4"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <rect x="3" y="2.2" width="10" height="11.6" rx="1.6" />
      <path d="M5.6 5.5h4.8M5.6 8h4.8M5.6 10.5h3" />
    </svg>
  );
}

function ProjectRailItem({
  item,
  onSelectProject,
  bindContextTriggers,
  resolveContextTarget,
  onFocusNode,
}) {
  const btnRef = React.useRef(null);
  const latestRef = React.useRef({ item, resolveContextTarget });
  latestRef.current = { item, resolveContextTarget };

  React.useLayoutEffect(() => {
    const btn = btnRef.current;
    if (!btn || typeof bindContextTriggers !== "function") return undefined;
    return bindContextTriggers(btn, () => {
      const cur = latestRef.current;
      return typeof cur.resolveContextTarget === "function"
        ? cur.resolveContextTarget(cur.item.id, cur.item.displayTitle, btn)
        : { id: cur.item.id, title: cur.item.displayTitle, opener: btn };
    });
  }, [bindContextTriggers]);

  const handleClick = (event) => {
    const btn = btnRef.current;
    const suppressUntil = Number((btn && btn.dataset && btn.dataset.suppressClickUntil) || 0);
    if (suppressUntil > Date.now()) {
      delete btn.dataset.suppressClickUntil;
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (
        event &&
        event.nativeEvent &&
        typeof event.nativeEvent.stopImmediatePropagation === "function"
      ) {
        event.nativeEvent.stopImmediatePropagation();
      }
      return;
    }
    if (typeof onSelectProject === "function") {
      onSelectProject(item.id);
    }
  };

  const handleKeyDown = (event) => {
    handleVerticalChoiceKeyDown(event, "#project-list", ".rail-project-tile", onFocusNode);
  };

  const tileClass = item.isSelected
    ? "rail-project-tile is-active"
    : item.isPending
      ? "rail-project-tile is-pending"
      : "rail-project-tile";

  return (
    <sakuga-choice-row
      className="rail-project-choice"
      role="presentation"
      data-project-key={item.id}
    >
      <button
        ref={btnRef}
        type="button"
        className={tileClass}
        role="option"
        aria-selected={item.isSelected ? "true" : "false"}
        aria-current={item.isSelected ? "page" : undefined}
        aria-busy={item.isPending ? "true" : undefined}
        aria-label={item.displayTitle}
        title={item.titleAttr}
        data-project-id={item.id}
        data-project-title={item.displayTitle}
        onClick={handleClick}
        onKeyDown={handleKeyDown}
      >
        <ProjectDocIcon />
        <span className="rail-project-code">{item.code}</span>
        {item.jobActive ? (
          <span className="rail-project-running-dot" aria-hidden="true" />
        ) : null}
      </button>
    </sakuga-choice-row>
  );
}

export function WorkspaceProjectRailList({
  items = [],
  onSelectProject,
  bindContextTriggers,
  resolveContextTarget,
  onFocusNode,
}) {
  return (
    <>
      {items.map((item) => (
        <ProjectRailItem
          key={item.id}
          item={item}
          onSelectProject={onSelectProject}
          bindContextTriggers={bindContextTriggers}
          resolveContextTarget={resolveContextTarget}
          onFocusNode={onFocusNode}
        />
      ))}
    </>
  );
}

function ChapterRow({ item, onActivateChapter, onToggleInclusion, onFocusNode }) {
  const keyboardActivatedRef = React.useRef(false);
  const inclusionBtnRef = React.useRef(null);

  const handleItemKeyDown = (event) => {
    if (handleVerticalChoiceKeyDown(event, "#chapter-list", ".chapter-item", onFocusNode)) {
      return;
    }
    if (event && (event.key === "Enter" || event.key === " ")) {
      keyboardActivatedRef.current = true;
    }
  };

  const resetKeyboardActivated = () => {
    keyboardActivatedRef.current = false;
  };

  const handleItemClick = (event) => {
    const clickedTitle = Boolean(
      event &&
        event.target &&
        typeof event.target.closest === "function" &&
        event.target.closest(".chapter-item-title"),
    );
    const fromKeyboard = keyboardActivatedRef.current;
    keyboardActivatedRef.current = false;
    const shouldReveal = clickedTitle || fromKeyboard;
    if (typeof onActivateChapter === "function") {
      onActivateChapter(item.id, {
        revealAction: shouldReveal,
        keepDrawerOpen: shouldReveal,
      });
    }
  };

  const handleDirectContainerClick = (event) => {
    if (event && event.target === event.currentTarget && typeof onActivateChapter === "function") {
      onActivateChapter(item.id, { revealAction: false, keepDrawerOpen: false });
    }
  };

  const handleInclusionClick = (event) => {
    if (event && typeof event.stopPropagation === "function") event.stopPropagation();
    if (inclusionBtnRef.current && typeof onToggleInclusion === "function") {
      onToggleInclusion(inclusionBtnRef.current);
    }
  };

  const handleInclusionWrapClick = (event) => {
    if (
      event &&
      event.target === event.currentTarget &&
      inclusionBtnRef.current &&
      typeof onToggleInclusion === "function"
    ) {
      onToggleInclusion(inclusionBtnRef.current);
    }
  };

  const inc = item.inclusion;

  return (
    <div
      className={item.isExcluded ? "chapter-row-wrap is-excluded" : "chapter-row-wrap"}
      data-chapter-key={item.scopeKey}
      data-chapter-id={String(item.id)}
      onClick={handleDirectContainerClick}
    >
      <sakuga-choice-row
        className="chapter-choice-row"
        data-chapter-key={item.scopeKey}
        onClick={handleDirectContainerClick}
      >
        <button
          type="button"
          className={item.isExcluded ? "chapter-item is-excluded" : "chapter-item"}
          data-chapter-id={String(item.id)}
          aria-current={item.isCurrent ? "true" : undefined}
          onKeyDown={handleItemKeyDown}
          onKeyUp={resetKeyboardActivated}
          onBlur={resetKeyboardActivated}
          onClick={handleItemClick}
        >
          <ChapterPageIcon />
          <div className="chapter-item-body">
            <div className="chapter-item-head">
              <span className="chapter-item-num">{item.numText}</span>
              <span className="chapter-excluded-badge" hidden={!item.isExcluded}>
                {item.excludedBadgeText}
              </span>
              {item.blockerTitle !== null ? (
                <span className="chapter-blocker-dot" title={item.blockerTitle} />
              ) : null}
            </div>
            <span className="chapter-item-title">{item.title}</span>
            <span className="chapter-item-meta">{item.metaText}</span>
          </div>
        </button>
      </sakuga-choice-row>

      <div
        className="chapter-inclusion-bar"
        data-chapter-id={String(item.id)}
        hidden={!item.showInclusionBar}
      >
        <sakuga-action
          className={
            inc.isExcluded
              ? "chapter-inclusion-action is-restore"
              : "chapter-inclusion-action"
          }
          variant="ghost"
          size="xs"
          onClick={handleInclusionWrapClick}
        >
          <button
            ref={inclusionBtnRef}
            type="button"
            className="chapter-inclusion-btn"
            data-project-id={inc.projectId}
            data-chapter-id={inc.chapterId}
            data-run-number={inc.runNumber}
            data-volume-id={inc.volumeId}
            data-scope-volume-id={inc.scopeVolumeId}
            data-next-included={inc.nextIncludedStr}
            data-chapter-title={inc.chapterTitle}
            disabled={inc.disabled}
            aria-label={inc.ariaLabel}
            title={inc.title}
            onClick={handleInclusionClick}
          >
            {inc.label}
          </button>
        </sakuga-action>
      </div>
    </div>
  );
}

export function WorkspaceChapterList({
  items = [],
  onActivateChapter,
  onToggleInclusion,
  onFocusNode,
}) {
  return (
    <>
      {items.map((item) => (
        <ChapterRow
          key={item.scopeKey}
          item={item}
          onActivateChapter={onActivateChapter}
          onToggleInclusion={onToggleInclusion}
          onFocusNode={onFocusNode}
        />
      ))}
    </>
  );
}

export function WorkspaceSelectOptions({ options = [] }) {
  return (
    <>
      {options.map((opt) => (
        <option
          key={opt.key !== undefined ? opt.key : opt.value}
          value={opt.value}
          disabled={opt.disabled ? true : undefined}
        >
          {opt.label}
        </option>
      ))}
    </>
  );
}

export function WorkspaceReaderSubtitle({
  hasChapter = false,
  text = "",
  durationText = "",
  projectId = "",
  chapterId = "",
  chapterText = "",
  titleAttr = "",
  expanded = false,
  onToggleChapterInclusionBar,
}) {
  if (!hasChapter) {
    return <span className="reader-subtitle-text">{text}</span>;
  }
  return (
    <>
      {durationText ? (
        <span className="reader-subtitle-prefix">{`${durationText} · `}</span>
      ) : null}
      <button
        type="button"
        id="reader-chapter-title-btn"
        className="reader-subtitle-btn"
        data-project-id={projectId}
        data-chapter-id={String(chapterId)}
        title={titleAttr}
        aria-controls="reader-chapter-inclusion"
        aria-expanded={expanded ? "true" : "false"}
        onClick={onToggleChapterInclusionBar}
      >
        {chapterText}
      </button>
    </>
  );
}

export function WorkspaceEditionRightsNote({
  noteText = "",
  disclosureText = "",
  licenseUrl = "",
  licenseLabel = "",
}) {
  return (
    <>
      {noteText ? <span>{noteText}</span> : null}
      {disclosureText ? (
        <span className="edition-rights-disclosure">
          {noteText ? ` ${disclosureText} ` : `${disclosureText} `}
          <a
            className="inline-license-link"
            href={licenseUrl}
            target="_blank"
            rel="noopener noreferrer"
          >
            {licenseLabel}
          </a>
        </span>
      ) : null}
    </>
  );
}
