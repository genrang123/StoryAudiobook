"use strict";

/*
 * StoryAudiobook Studio i18n Catalog — Workspace, Chapters, Phases & Project CRUD (assets/i18n-workspace.js)
 *
 * Canonical Vietnamese gettext-style source templates mapped to English translations.
 * Registered into window.StudioI18n via StudioI18n.register().
 */
(() => {
  const globalObj = typeof window !== "undefined" ? window : globalThis;
  const i18n = globalObj && globalObj.StudioI18n;
  if (!i18n || typeof i18n.register !== "function") return;

  i18n.register({
    // Phase short labels, panel titles, status badges, units & progress labels
    "Phân tích": "Analyze",
    "Dịch": "Translate",
    "Gán giọng": { one: "Assign voice", other: "Assign voices" },
    "Tạo audio": "Audio",
    "Ghép": "Merge",

    "1. Phân tích": "1. Analyze",
    "2. Dịch": "2. Translate",
    "3. Gán giọng": "3. Assign voices",
    "4. Tạo audio": "4. Synthesize audio",
    "5. Ghép audio": "5. Merge audio",

    "Đã xong": "Done",
    "Đang chạy": "Running",
    "Đang dở": "In progress",
    "Chờ xác nhận": "Needs review",
    "Bị chặn": "Blocked",
    "Chờ chạy": "Pending",
    "Đang chờ nền": "Waiting",
    "Chờ bước trước": "Waiting on prior step",

    "chương": "chapters",
    "vai": "roles",
    "tệp gộp": "merged files",
    "mục": "items",

    "{done}/{total} chương": {
      one: "{done}/{total} chapter",
      other: "{done}/{total} chapters",
    },
    "{done}/{total} vai": {
      one: "{done}/{total} role",
      other: "{done}/{total} roles",
    },
    "{done}/{total} tệp gộp": {
      one: "{done}/{total} merged file",
      other: "{done}/{total} merged files",
    },
    "{done}/{total} mục": {
      one: "{done}/{total} item",
      other: "{done}/{total} items",
    },

    "Tiến trình 5 bước": "5-step progress",
    "Tiến độ bước 1: Phân tích": "Step 1 progress: Analyze",
    "Tiến độ bước 2: Dịch kịch bản": "Step 2 progress: Translate script",
    "Tiến độ bước 3: Gán giọng đọc": "Step 3 progress: Assign voices",
    "Tiến độ bước 4: Tạo audio chương": "Step 4 progress: Synthesize chapter audio",
    "Tiến độ bước 5: Ghép và xuất MP3": "Step 5 progress: Merge & export MP3",
    "Tiến độ bước {label}": "Step progress: {label}",
    "Hoàn tất ✓": "Done ✓",

    "{label} — {badge}": "{label} — {badge}",
    "{label} — {badge} ({done}/{total})": "{label} — {badge} ({done}/{total})",

    // Default AI consent & cost notices (shared constants)
    "Văn bản các chương đã chọn sẽ được gửi tới máy chủ AI ở các bước có dùng AI (1. Phân tích, 2. Dịch, và tuỳ chọn 3. Gán giọng bằng AI). Các bước 4. Tạo audio và 5. Ghép audio chạy hoàn toàn cục bộ trên máy.":
      "Text from the selected chapters will be sent to the AI server for AI-powered steps (1. Analyze, 2. Translate, and optionally 3. AI voice assignment). Steps 4. Synthesize audio and 5. Merge audio run entirely locally on your machine.",
    "Các yêu cầu gửi tới máy chủ AI có thể phát sinh chi phí theo biểu giá nhà cung cấp của bạn.":
      "Requests sent to the AI server may incur charges according to your provider's pricing.",

    // Word counts, scope & run labels
    "{count}k từ": "{count}k words",
    "{count} từ": {
      one: "{count} word",
      other: "{count} words",
    },
    "Tất cả ({count} tập)": {
      one: "All ({count} volume)",
      other: "All ({count} volumes)",
    },
    "Toàn bộ truyện": "Entire book",
    "Tập {id}: {title}": "Volume {id}: {title}",
    "Tập {id}": "Volume {id}",
    "chính": "main",
    "đang mở": "active",
    "Bản #{number} ({tags})": "Run #{number} ({tags})",
    "Bản #{number}": "Run #{number}",

    // HTTP & upload hints
    "Yêu cầu thất bại (HTTP {status}).": "Request failed (HTTP {status}).",
    "Hỗ trợ .epub và .pdf có lớp văn bản (tối đa {mb} MB).":
      "Supports .epub and text-based .pdf (up to {mb} MB).",
    "Không thể tải lại dự án.": "Could not reload project.",

    // Project rail, context menu, rename & delete dialogs
    "Tùy chọn dự án": "Project options",
    "Đổi tên": "Rename",
    "Xóa dự án": "Delete project",
    "Dự án đang chạy tác vụ nền.": "This project has a background task running.",
    "{title} — Đang mở (bấm để tải lại)": "{title} — Open (click to reload)",
    "Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi tên.":
      "This project has a background task running. Pause it or wait for it to finish before renaming.",
    "Dự án đang chạy tác vụ nền. Hãy đợi hoàn tất hoặc tạm dừng trước khi đổi tên.":
      "This project has a background task running. Wait for it to finish or pause it before renaming.",
    "Tên dự án không được để trống.": "Project name cannot be empty.",
    'Đã đổi tên dự án thành "{title}".': 'Renamed project to "{title}".',
    "Không thể đổi tên dự án.": "Could not rename project.",
    "Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi xóa.":
      "This project has a background task running. Pause it or wait for it to finish before deleting.",
    "Dự án đang chạy tác vụ nền. Hãy đợi hoàn tất hoặc tạm dừng trước khi xóa.":
      "This project has a background task running. Wait for it to finish or pause it before deleting.",
    'Đã xóa dự án "{title}".': 'Deleted project "{title}".',
    "Không thể xóa dự án.": "Could not delete project.",

    // Chapter list, metadata, inclusion controls & reader header
    "Chương {index}": "Chapter {index}",
    "Chương {index}: {title}": "Chapter {index}: {title}",
    "{project} - Tập {volume} Chương {chapter}": "{project} - Volume {volume} Chapter {chapter}",
    "MP3 sẵn sàng": "MP3 ready",
    "Trong MP3 gộp": "In merged MP3",
    "Đã dịch": "Translated",
    "Đã bỏ qua": "Skipped",
    "Bỏ qua chương": "Skip chapter",
    "Đưa vào lại": "Include again",
    "Đưa vào lại Chương {index}: {title}": "Include Chapter {index} again: {title}",
    "Bỏ qua Chương {index}: {title}": "Skip Chapter {index}: {title}",
    "Dự án đang chạy tác vụ nền — hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương.":
      "This project has a background task running — pause it or wait for it to finish before changing chapters.",
    "Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi thay đổi chương.":
      "This project has a background task running. Pause it or wait for it to finish before changing chapters.",
    'Đã đưa "{title}" vào lại danh sách xử lý.': 'Restored "{title}" to the processing list.',
    'Đã bỏ qua "{title}" khỏi phạm vi xử lý.': 'Skipped "{title}" from the processing scope.',
    "Đã đưa chương #{id} vào lại danh sách xử lý.": "Restored chapter #{id} to the processing list.",
    "Đã bỏ qua chương #{id} khỏi phạm vi xử lý.": "Skipped chapter #{id} from the processing scope.",
    "Không thể cập nhật trạng thái chương.": "Could not update chapter status.",
    "Cần kiểm tra": "Needs review",
    "Chọn hoặc tạo dự án để xem danh sách chương.": "Select or create a project to view its chapters.",
    "Chưa có chương nào trong phạm vi này.": "No chapters in this scope yet.",
    "Nhập tệp EPUB hoặc PDF cục bộ để bắt đầu.": "Import a local EPUB or PDF file to get started.",
    "Bấm để hiện tùy chọn bỏ qua hoặc đưa chương vào lại":
      "Click to show skip or restore options for this chapter",

    // Phase panel actions, reruns & pausing/blocker status
    "Đang chờ hoàn tất điểm an toàn để tạm dừng…": "Waiting for a safe checkpoint to pause…",
    "Chưa có dữ liệu trạng thái cho bước này.": "No status data for this step yet.",
    "Đang xử lý bước này…": "Processing this step…",
    "Chạy bước này": "Run this step",
    "Đang tạm dừng…": "Pausing…",
    "Tạm dừng": "Pause",
    "Sửa người nói": "Fix speakers",
    "Mở Cài đặt": "Open Settings",
    "Xác nhận gửi lại": "Confirm resend",
    "Chạy lại {heading}": "Rerun {heading}",
    "{label} (cần tạo lại MP3 từng chương trước)": "{label} (regenerate chapter MP3s first)",
    "{label} (giữ nguyên giọng đã gán ở các tập trước, chỉ gán vai mới)":
      "{label} (keeps voices from earlier volumes, assigns only new roles)",

    // Output pane primary action, costs, folder button, merged audio & job status box
    "Bắt đầu": "Start",
    "Tiếp tục": "Continue",
    "Đã hoàn tất": "Completed",
    "Chọn hoặc tạo dự án để tự động chạy 5 bước.": "Select or create a project to auto-run all 5 steps.",
    "Chọn hoặc tạo dự án để chạy từng bước một.": "Select or create a project to run one step at a time.",
    "Đang chạy bước {label} ở Tập {volume}…": "Running {label} in Volume {volume}…",
    "Đang chạy bước {label}…": "Running {label}…",
    "Đang xử lý nền ở Tập {volume}…": "Running in background for Volume {volume}…",
    "Đang xử lý nền…": "Running in background…",
    "Dự án chưa hỗ trợ chạy quy trình 5 bước trên Studio web.":
      "This project does not support the 5-step pipeline in Web Studio.",
    "Đã hoàn tất cả 5 bước trong phạm vi hiện tại.": "All 5 steps are completed for the current scope.",
    "bước {index}. {label}": "step {index}. {label}",
    "Bước {index} đã xong · {detail}": "Step {index} done · {detail}",
    "Cần sửa người nói trước khi tiếp tục {step}.": "Fix speakers before continuing {step}.",
    "Thiếu cấu hình để chạy {step}.": "Missing configuration to run {step}.",
    "Có yêu cầu AI chưa rõ kết quả ở {step}.": "An AI request has an uncertain outcome in {step}.",
    "Chưa đủ điều kiện để chạy {step}.": "Prerequisites not met to run {step}.",
    "Đã bật chế độ tự động · Chạy tiếp từ {step} tới bước 5 (có thể dùng AI)":
      "Auto on · Continue from {step} through step 5 (may use AI)",
    "Đã bật chế độ tự động · Chạy tiếp từ {step} tới bước 5 (cục bộ, 0 phí AI)":
      "Auto on · Continue from {step} through step 5 (local, 0 AI cost)",
    "Đã bật chế độ tự động · Tự động chạy 5 bước từ {step} tới Ghép MP3 (có thể dùng AI)":
      "Auto on · Auto-run 5 steps from {step} to Merge MP3 (may use AI)",
    "Đã bật chế độ tự động · Tự động chạy 5 bước từ {step} tới Ghép MP3 (cục bộ, 0 phí AI)":
      "Auto on · Auto-run 5 steps from {step} to Merge MP3 (local, 0 AI cost)",
    "Đã tắt chế độ tự động · Chạy riêng {step} (có thể dùng AI)": "Auto off · Run {step} only (may use AI)",
    "Đã tắt chế độ tự động · Chạy riêng {step} (cục bộ, 0 phí AI)": "Auto off · Run {step} only (local, 0 AI cost)",

    "Chọn dự án có tệp MP3 để mở thư mục cục bộ.": "Select a project with MP3 files to open its local folder.",
    "Mở thư mục MP3 cục bộ (chưa chọn dự án)": "Open local MP3 folder (no project selected)",
    "Mở thư mục MP3 cục bộ của dự án hiện tại ({count} tệp MP3)": {
      one: "Open local MP3 folder for the current project ({count} MP3 file)",
      other: "Open local MP3 folder for the current project ({count} MP3 files)",
    },
    "Mở thư mục MP3 cục bộ của dự án hiện tại": "Open local MP3 folder for the current project",
    "Dự án chưa có tệp MP3 nào. Hoàn tất bước 4 (Tạo audio) để tạo MP3.":
      "This project has no MP3 files yet. Complete step 4 (Synthesize audio) to generate MP3s.",
    "Mở thư mục MP3 cục bộ (chưa có tệp MP3)": "Open local MP3 folder (no MP3 files yet)",

    "Giọng đọc": "Voices",
    "Giọng đọc · {name}": "Voices · {name}",
    "Chọn hoặc tạo dự án để xem danh sách giọng đọc.": "Select or create a project to view voices.",
    "Nghe MP3 gộp ({scope})": "Play merged MP3 ({scope})",
    "Tải MP3 gộp ({scope})": "Download merged MP3 ({scope})",
    "Tải tệp MP3 gộp ({scope})": "Download merged MP3 file ({scope})",
    "MP3 gộp · {scope}": "Merged MP3 · {scope}",
    "Chưa có tệp MP3 gộp hiện hành cho phạm vi này.": "No current merged MP3 file for this scope.",
    "Liên kết MP3 đã cũ hoặc không còn hiệu lực. Đang tải lại trạng thái mới nhất…":
      "This MP3 link is stale or no longer valid. Reloading the latest state…",
    "Không thể tải tệp MP3 lúc này.": "Could not download the MP3 file right now.",
    "Không phát được tệp MP3 này.": "Could not play this MP3 file.",

    "Đang chạy nền…": "Running in background…",
    "Có yêu cầu AI chưa rõ kết quả cần xác nhận trước khi gửi lại.":
      "An AI request has an uncertain outcome and needs confirmation before retrying.",
    "Có {count} đoạn thoại gắn SYS_NARRATOR tại {chapter}.": {
      one: "{count} dialogue line is assigned to SYS_NARRATOR in {chapter}.",
      other: "{count} dialogue lines are assigned to SYS_NARRATOR in {chapter}.",
    },
    "Thiếu cấu hình để tiếp tục.": "Missing configuration to continue.",

    // Voices sidebar
    "Chưa gán giọng": "No voice assigned",
    "Chưa rõ": "Unknown",
    "Khác mô hình ({label})": "Different model ({label})",
    "Ngoài danh mục ({label})": "Not in catalog ({label})",
    "Nam": "Male",
    "Nữ": "Female",
    "Chưa có nhân vật. Chạy bước 1 (Phân tích) để nhận diện nhân vật.":
      "No characters yet. Run step 1 (Analyze) to detect characters.",
    "Đổi giọng": "Change voice",
    "Đổi giọng cho {name}": "Change voice for {name}",
    "Gán giọng cho {name}": "Assign voice for {name}",

    // Multilingual edition controls, rights, previous export & single-voice confirmation
    "Tiếng Việt": "Vietnamese",
    "Tiếng Anh (Mỹ)": "English (US)",
    "Quan thoại (Giản thể)": "Mandarin (Simplified)",
    "Tiếng Anh": "English",
    "Tiếng Trung": "Chinese",
    "Tiếng Nhật": "Japanese",
    "Tiếng Hàn": "Korean",
    "Đọc nguyên tác": "Read original",
    "Dịch sang {language}": "Translate to {language}",
    "Giữ nguyên chính tả và chữ viết gốc; bỏ qua bước dịch.":
      "Preserves original spelling and script; skips translation.",
    "Mặc định dịch sang tiếng Anh Mỹ hoặc Quan thoại chữ giản thể.":
      "Translates by default to US English or Simplified Mandarin.",
    "Cá nhân": "Personal",
    "Đủ quyền bán": "Commercial ready",
    "Chưa xác minh quyền bán": "Commercial rights unverified",
    "Bản Để bán yêu cầu tất cả giọng trong MP3 đã được xác minh quyền thương mại. Bạn vẫn có thể dịch và biên tập trước.":
      "Commercial editions require every voice included in the MP3 to have verified commercial rights. You can still translate and edit first.",
    "Cần tạo lại": "Needs rebuild",
    "Cần xem lại": "Needs review",
    "Ngôn ngữ gốc của tập: {language}": "Volume source language: {language}",
    "Chưa rõ ngôn ngữ gốc của tập này. Chọn và xác nhận trước khi chạy.":
      "Source language for this volume is unknown. Choose and confirm it before running.",
    "Cập nhật ngôn ngữ gốc": "Update source language",
    "Xác nhận ngôn ngữ gốc": "Confirm source language",
    "Hãy xác nhận ngôn ngữ gốc của tập trước khi bắt đầu.":
      "Please confirm the volume's source language before starting.",
    "Hãy chọn ngôn ngữ gốc của tập trước khi xác nhận.":
      "Please choose a source language for this volume before confirming.",
    "Hãy nhập mã ngôn ngữ BCP47 hợp lệ (ví dụ: fr, ar, pt-BR, en-GB, zh-Hant).":
      "Enter a valid BCP47 language code (for example: fr, ar, pt-BR, en-GB, zh-Hant).",
    "Đã xác nhận ngôn ngữ gốc: {language}.": "Confirmed source language: {language}.",
    "Đã chuyển sang bản {language}.": "Switched to {language} edition.",
    "Đã chuyển mục đích bản này sang Để bán.": "Switched this edition's purpose to Commercial.",
    "Đã chuyển mục đích bản này sang Nghe cá nhân.": "Switched this edition's purpose to Personal listening.",
    "Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi bản ngôn ngữ.":
      "This project has a background task running. Pause it or wait for it to finish before changing edition settings.",
    "Bản ngôn ngữ hoặc phiên bản đã thay đổi. Đang đồng bộ lại…":
      "Edition or run has changed. Reloading latest state…",
    "Không thể cập nhật thiết lập bản ngôn ngữ.": "Could not update edition settings.",
    "Bản xuất trước": "Previous export",
    "Bản xuất trước · {language}": "Previous export · {language}",
    "Bản xuất trước · {language} · {scope}": "Previous export · {language} · {scope}",
    "Bản xuất trước · {scope}": "Previous export · {scope}",
    "Nội dung hoặc giọng đã đổi — bản mới chỉ thay thế bản tải mặc định sau khi tạo và ghép lại.":
      "Content or voices changed — a new build replaces the default download only after audio is rebuilt and merged.",
    "Giữ lại bản MP3 đã xuất gần nhất để nghe đối chiếu.":
      "Keeps the most recent exported MP3 available for comparison.",
    "Nghe bản xuất trước": "Play previous export",
    "Nghe bản xuất trước ({language})": "Play previous export ({language})",
    "Tải bản xuất trước": "Download previous export",
    "Tải bản xuất trước ({language})": "Download previous export ({language})",
    "Chưa có bản xuất trước khả dụng cho phạm vi này.": "No previous export is available for this scope.",
    "Tải MP3 gộp · {language} ({scope})": "Download merged MP3 · {language} ({scope})",
    "Tải tệp MP3 gộp · {language} ({scope})": "Download merged MP3 file · {language} ({scope})",
    "Nghe MP3 gộp · {language} ({scope})": "Play merged MP3 · {language} ({scope})",
    "MP3 gộp · {language} · {scope}": "Merged MP3 · {language} · {scope}",
    "{label} · Chưa xác minh quyền bán": "{label} · Commercial rights unverified",
    "Hiện có {count} vai đã được gán giọng. Xác nhận sẽ thay thế tất cả giọng đã gán trong bản này bằng một giọng duy nhất.": {
      one: "{count} role already has an assigned voice. Confirming will replace all assigned voices in this edition with a single voice.",
      other: "{count} roles already have assigned voices. Confirming will replace all assigned voices in this edition with a single voice.",
    },
    "Ghi đè {count} vai": {
      one: "Overwrite {count} role",
      other: "Overwrite {count} roles",
    },
    "Đã áp dụng giọng «{voice}» cho cả cuốn.": "Applied voice “{voice}” to the whole book.",
    "Dự án đang chạy tác vụ nền. Hãy tạm dừng hoặc đợi hoàn tất trước khi đổi giọng.":
      "This project has a background task running. Pause it or wait for it to finish before changing voices.",
    "Không thể áp dụng một giọng cho cả cuốn.": "Could not apply a single voice to the whole book.",
    "Bản xuất trước chưa được xác minh quyền thương mại nên không cho tải ở chế độ Để bán.":
      "The previous export does not have verified commercial rights, so downloading is blocked in Commercial mode.",
    "Lưu ý Supertonic 3 (chỉ tiếng Anh · chỉ giọng mẫu đăng ký, không áp dụng cho mọi tệp thủ công hay Quan thoại): nhà phát hành phải công bố rõ bản đọc do máy tạo (OpenRAIL mục (e)).":
      "Supertonic 3 notice (English only · registered presets only, not all manual files or Mandarin): the publisher must explicitly disclose machine-generated narration (OpenRAIL use restriction (e)).",
    "Giấy phép OpenRAIL": "OpenRAIL License",
    "Tự động ({engine})": "Auto ({engine})",
    "Tự động (theo ứng dụng)": "Auto (app default)",
    "Đã đặt bộ đọc bản này theo Tự động (cài đặt ứng dụng).":
      "Set this edition's engine to Auto (app default).",
    "Đã chọn bộ đọc {engine} cho bản ngôn ngữ này.":
      "Selected {engine} for this language edition.",
    "Đổi": "Change",
    "Đóng": "Close",
    "Đổi ngôn ngữ gốc của tập": "Change volume source language",
    "Đóng tùy chọn ngôn ngữ gốc": "Close source language editor",
  });
})();
