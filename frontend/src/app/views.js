/**
 * Explicit named-export registry of React presentation views consumed by
 * `frontend/src/app/environment.jsx` via namespace import.
 */

export {
  PlayerPlayPauseGlyphs,
  PlayerTimeReadout,
  PlayerTrackBadge,
  PlayerTrackTitle,
} from "../features/player/components/PlayerPresentation.jsx";

export {
  ReaderBlockerBar,
  ReaderCardsWindow,
  ReaderEmptyState,
} from "../features/reader/components/ReaderView.jsx";

export {
  TranslationCompareView,
  TranslationMessageView,
} from "../features/reader/components/TranslationView.jsx";

export {
  SettingsTtsInstallCard,
} from "../features/settings/components/SettingsInstallCard.jsx";

export {
  SettingsReadinessList,
  SettingsUsageRows,
} from "../features/settings/components/SettingsOverview.jsx";

export {
  SettingsOmniDetailState,
  SettingsOmniSampleChips,
  SettingsVoiceCatalogList,
  SettingsVoiceLibraryState,
  SettingsVoicePreviewAudio,
} from "../features/settings/components/SettingsVoiceLibrary.jsx";

export {
  DialogUncertainItemsList,
} from "../features/studio/components/DialogStatus.jsx";

export {
  WorkspaceChapterList,
  WorkspaceEditionRightsNote,
  WorkspaceProjectRailList,
  WorkspaceReaderSubtitle,
  WorkspaceSelectOptions,
} from "../features/studio/components/Workspace.jsx";

export {
  WorkspacePhasePanel,
} from "../features/studio/components/WorkspacePhase.jsx";

export {
  WorkspaceJobLogsList,
  WorkspaceJobStatusActions,
  WorkspaceSidebarVoicesList,
} from "../features/studio/components/WorkspaceSidebar.jsx";

export {
  BatchDialogView,
} from "../features/voices/components/BatchDialogView.jsx";

export {
  BatchProgressBanner,
  BatchSummaryBar,
} from "../features/voices/components/BatchProgressBanner.jsx";

export {
  BatchReviewRow,
} from "../features/voices/components/BatchReviewRow.jsx";

export {
  DialogPrimaryNeutralOptions,
  DialogVoiceCatalogOptions,
  DialogVoiceRoleInfo,
} from "../features/voices/components/DialogVoice.jsx";

export {
  VoicesRoleCard,
} from "../features/voices/components/VoicesRoleCard.jsx";

export {
  VoicesSingleVoicePanel,
} from "../features/voices/components/VoicesSingleVoicePanel.jsx";

export {
  VoicesView,
} from "../features/voices/components/VoicesView.jsx";
