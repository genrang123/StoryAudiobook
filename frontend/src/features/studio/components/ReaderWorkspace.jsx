import React, { useRef } from "react";
import { ReaderHeader } from "./ReaderHeader.jsx";
import { DownloadIcon, Seek15Icon, VolumeIcon } from "../../../shared/components/Icons.jsx";
import { bindStudioControlProps, useStudioEvents } from "../StudioEvents.jsx";
import { useListeningDock } from "../../player/player.jsx";
import { useInertSync, useWorkspaceSlice } from "../presentation/index.js";
import {
  useI18n,
  useLocalizedDefaultAttrs,
  useLocalizedDefaultText,
  useLocalizedRootRef,
  useLocalizedSakugaSelectRef,
} from "../../../i18n/index.jsx";

const PLAYBACK_SPEED_OPTIONS = [
  { value: "0.75", label: "0,75× (150 từ/phút)" },
  { value: "1", label: "1× (200 từ/phút)" },
  { value: "1.25", label: "1,25× (250 từ/phút)" },
  { value: "1.5", label: "1,5× (300 từ/phút)" },
  { value: "2", label: "2× (400 từ/phút)" },
];

const AUTO_SCROLL_OPTIONS = [
  { value: "on", label: "Bật" },
  { value: "off", label: "Tắt" },
];

export function ListeningDock() {
  const { i18n, t } = useI18n();
  const studioEvents = useStudioEvents();
  const workspaceEvents = studioEvents.workspaceAndOutput;
  const session = studioEvents.session;
  const player =
    (session && session.services && session.services.player) ||
    (session && session.actions && typeof session.actions.playerApi === "function"
      ? session.actions.playerApi()
      : null);

  const liveTranslate = i18n && !i18n.__studioI18nFallback ? t : undefined;
  const dock = useListeningDock(player, liveTranslate);
  const tr = liveTranslate || dock.t || t;
  const {
    isBound,
    pres,
    clock,
    playPause,
    volumeOpen,
    seekValue,
    speedValue,
    autoScrollValue,
    Views,
    refs,
    handlers,
  } = dock;
  const {
    PlayerTrackTitle,
    PlayerTrackBadge,
    PlayerTimeReadout,
    PlayerPlayPauseGlyphs,
  } = Views;

  const dockRootRef = useLocalizedRootRef(refs.dockRef);
  const playerTitleDefaultRef = useLocalizedDefaultText("Chưa chọn chương phát");
  const playPauseDefaultRef = useLocalizedDefaultAttrs(
    {
      "aria-label": "Phát",
      title: "Phát / Tạm dừng",
    },
    refs.playPauseBtnRef,
  );
  const playerDownloadProps = bindStudioControlProps(workspaceEvents, "playerDownloadLink");
  const playerDownloadDefaultRef = useLocalizedDefaultAttrs(
    {
      "aria-label": "Tải MP3 chương hiện tại",
      title: "Tải MP3 chương",
    },
    playerDownloadProps.ref,
  );
  const playbackSpeedRef = useLocalizedSakugaSelectRef(refs.speedSelectNodeRef);
  const autoScrollRef = useLocalizedSakugaSelectRef(refs.autoScrollSelectNodeRef);

  const dl = pres.download;

  return (
    <section
      id="listening-dock"
      ref={dockRootRef}
      className={pres.enabled ? "listening-dock shrink-0" : "listening-dock is-idle shrink-0"}
      aria-label={tr("Trình phát sóng âm sách nói")}
      data-i18n-attrs="aria-label"
      data-track-kind={isBound ? pres.trackKind : undefined}
      data-previous-export={isBound ? (pres.isPrevious ? "1" : "") : undefined}
      data-edition-language={isBound ? pres.editionLanguage : undefined}
      hidden={!pres.enabled}
    >
      <audio id="audio-player" ref={refs.audioRef} preload="metadata" hidden></audio>
      <span
        id="player-title"
        ref={isBound ? undefined : playerTitleDefaultRef}
        className="sr-only"
        data-i18n={isBound ? undefined : ""}
      >
        {isBound ? <PlayerTrackTitle text={pres.titleSr} /> : "Chưa chọn chương phát"}
      </span>
      <div
        id="player-track-badge"
        className={
          pres.showBadge && pres.isPrevious
            ? "dock-track-badge is-previous-export"
            : "dock-track-badge"
        }
        data-merged-scope={pres.showBadge ? pres.scope : undefined}
        data-previous-export={pres.showBadge ? (pres.isPrevious ? "1" : "") : undefined}
        data-edition-language={pres.showBadge ? pres.editionLanguage : undefined}
        hidden={!pres.showBadge}
      >
        {pres.showBadge ? <PlayerTrackBadge text={pres.badgeText} /> : null}
      </div>

      <div id="waveform-wrap" ref={refs.waveformWrapRef} className="waveform-wrap">
        <canvas
          id="waveform-canvas"
          ref={refs.canvasRef}
          className="waveform-canvas"
          aria-hidden="true"
        ></canvas>
        <input
          id="seek-range"
          ref={refs.seekRangeRef}
          className="waveform-seek-range"
          type="range"
          min="0"
          max="1000"
          step="1"
          value={seekValue}
          aria-label={tr("Tua thời gian phát")}
          data-i18n-attrs="aria-label"
          disabled={!pres.enabled}
          onPointerDown={handlers.onSeekPointerDown}
          onPointerUp={handlers.onSeekRelease}
          onPointerCancel={handlers.onSeekRelease}
          onBlur={handlers.onSeekRelease}
          onChange={handlers.onSeekChange}
        />
      </div>

      <div className="dock-controls-bar grid items-stretch">
        <div className="dock-box dock-transport">
          <div className="dock-transport-btns inline-flex shrink-0 items-center">
            <sakuga-studio-button
              ref={refs.seekBackHostRef}
              variant="icon"
              sfx="none"
              className="dock-icon-sk"
            >
              <button
                id="seek-back-btn"
                ref={refs.seekBackBtnRef}
                className="dock-transport-btn"
                type="button"
                aria-label={tr("Tua lùi 15 giây")}
                title={tr("Tua lùi 15 giây")}
                data-i18n-attrs="aria-label,title"
                disabled={!pres.enabled}
                onClick={handlers.onSeekBack}
              >
                <Seek15Icon direction="back" />
              </button>
            </sakuga-studio-button>

            <sakuga-studio-button
              ref={refs.playPauseHostRef}
              variant="icon"
              sfx="none"
              className="dock-icon-sk"
            >
              <button
                id="play-pause-btn"
                ref={isBound ? refs.playPauseBtnRef : playPauseDefaultRef}
                className="dock-transport-btn dock-play-btn"
                type="button"
                aria-label={isBound ? playPause.ariaLabel : "Phát"}
                title={isBound ? playPause.title : "Phát / Tạm dừng"}
                data-i18n-attrs={isBound ? undefined : "aria-label,title"}
                disabled={!pres.enabled}
                onClick={handlers.onTogglePlayPause}
              >
                <PlayerPlayPauseGlyphs isPlaying={playPause.isPlaying} />
              </button>
            </sakuga-studio-button>

            <sakuga-studio-button
              ref={refs.seekFwdHostRef}
              variant="icon"
              sfx="none"
              className="dock-icon-sk"
            >
              <button
                id="seek-fwd-btn"
                ref={refs.seekFwdBtnRef}
                className="dock-transport-btn"
                type="button"
                aria-label={tr("Tua tới 15 giây")}
                title={tr("Tua tới 15 giây")}
                data-i18n-attrs="aria-label,title"
                disabled={!pres.enabled}
                onClick={handlers.onSeekForward}
              >
                <Seek15Icon direction="forward" />
              </button>
            </sakuga-studio-button>
          </div>

          <span id="player-time" className="dock-time">
            <PlayerTimeReadout
              currentClock={clock.currentClock}
              durationClock={clock.durationClock}
            />
          </span>

          <div className="dock-transport-tail inline-flex shrink-0 items-center">
            <div className="volume-control-wrap">
              <sakuga-action variant="icon" size="xs">
                <button
                  id="volume-toggle-btn"
                  ref={refs.volumeToggleRef}
                  className="dock-util-btn"
                  type="button"
                  aria-label={tr("Âm lượng")}
                  aria-expanded={volumeOpen ? "true" : "false"}
                  aria-controls="volume-popover"
                  title={tr("Âm lượng")}
                  data-i18n-attrs="aria-label,title"
                  onClick={handlers.onVolumeToggleClick}
                >
                  <VolumeIcon />
                </button>
              </sakuga-action>
              <div
                id="volume-popover"
                ref={refs.volumePopoverRef}
                className="volume-popover"
                role="region"
                aria-label={tr("Điều chỉnh âm lượng")}
                data-i18n-attrs="aria-label"
                hidden={!volumeOpen}
                onKeyDown={handlers.onVolumePopoverKeyDown}
              >
                <span id="player-volume-label" className="volume-popover-label" data-i18n="">
                  {tr("Âm lượng")}
                </span>
                <sakuga-slider
                  id="player-volume-slider"
                  ref={refs.volumeSliderRef}
                  className="dock-volume-slider"
                  min="0"
                  max="100"
                  step="1"
                  value="30"
                  unit="%"
                  label={tr("Âm lượng")}
                  name="volume"
                  data-i18n-attrs="label"
                ></sakuga-slider>
              </div>
            </div>

            <sakuga-action variant="icon" size="xs">
              <a
                id="player-download-link"
                className="dock-util-btn"
                hidden={!dl.visible}
                href={dl.visible ? dl.href : undefined}
                download={isBound ? (dl.visible ? dl.filename : undefined) : ""}
                aria-label={isBound ? dl.ariaLabel : "Tải MP3 chương hiện tại"}
                title={isBound ? dl.title : "Tải MP3 chương"}
                data-i18n-attrs={isBound ? undefined : "aria-label,title"}
                data-track-kind={dl.visible ? dl.trackKind : undefined}
                data-previous-export={dl.visible ? dl.previousExport : undefined}
                data-edition-language={dl.visible ? dl.editionLanguage : undefined}
                {...playerDownloadProps}
                ref={isBound ? playerDownloadProps.ref : playerDownloadDefaultRef}
              >
                <DownloadIcon />
              </a>
            </sakuga-action>
          </div>
        </div>

        <div className="dock-box dock-select-box">
          <span className="dock-box-label" data-i18n="">
            {tr("Tốc độ phát")}
          </span>
          <sakuga-select
            id="playback-speed-select"
            ref={playbackSpeedRef}
            className="dock-inline-select"
            label={tr("Tốc độ phát")}
            data-i18n-attrs="label"
            value={speedValue}
            onChange={handlers.onSpeedChange}
          >
            {PLAYBACK_SPEED_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value} data-i18n="">
                {tr(opt.label)}
              </option>
            ))}
          </sakuga-select>
        </div>

        <div className="dock-box dock-select-box">
          <span className="dock-box-label" data-i18n="">
            {tr("Tự cuộn")}
          </span>
          <sakuga-select
            id="auto-scroll-select"
            ref={autoScrollRef}
            className="dock-inline-select"
            label={tr("Tự cuộn")}
            data-i18n-attrs="label"
            value={autoScrollValue}
            onChange={handlers.onAutoScrollChange}
          >
            {AUTO_SCROLL_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value} data-i18n="">
                {tr(opt.label)}
              </option>
            ))}
          </sakuga-select>
        </div>
      </div>
    </section>
  );
}

export function ReaderWorkspace() {
  const { t } = useI18n();
  const drawers = useWorkspaceSlice("drawers");
  const phases = useWorkspaceSlice("phases");
  const readerPaneRef = useRef(null);
  const localizedReaderPaneRef = useLocalizedRootRef(readerPaneRef);

  useInertSync(readerPaneRef, drawers.backgroundInert);

  return (
    <main
      id="reader-pane"
      ref={localizedReaderPaneRef}
      className="reader-pane flex min-h-0 min-w-0 flex-col"
      aria-hidden={drawers.backgroundInert ? "true" : undefined}
      tabIndex={-1}
    >
      <ReaderHeader />

      <section
        id="reader-scroll"
        className={
          phases.specialtyPhaseActive
            ? "reader-scroll min-h-0 flex-1 overflow-y-auto is-specialty-phase"
            : "reader-scroll min-h-0 flex-1 overflow-y-auto"
        }
        aria-label={t("Nội dung bản dịch chỉ xem")}
        data-i18n-attrs="aria-label"
      >
        <section
          id="phase-translation-view"
          className="phase-workspace-host phase-translation-view"
          aria-label={t("Bản dịch theo chương")}
          data-i18n-attrs="aria-label"
          hidden={phases.translationViewHidden}
        ></section>
        <section
          id="phase-voices-view"
          className="phase-workspace-host phase-voices-view"
          aria-label={t("Danh sách giọng đọc theo vai")}
          data-i18n-attrs="aria-label"
          hidden={phases.voicesViewHidden}
        ></section>
        <div id="reader-blocker-bar" className="reader-blocker-bar" hidden></div>
        <div id="reader-empty" className="reader-empty" hidden></div>
        <div id="reader-spacer-top" className="reader-spacer" aria-hidden="true"></div>
        <div id="reader-cards" className="reader-cards"></div>
        <div id="reader-spacer-bottom" className="reader-spacer" aria-hidden="true"></div>
      </section>

      <ListeningDock />
    </main>
  );
}
