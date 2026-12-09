"use strict";

/*
 * StoryAudiobook Studio i18n Catalog — Reader, Player, Phase 2/3 & Sakuga Shadow Adapters
 *
 * Canonical Vietnamese gettext-style source templates mapped to English translations.
 * Registered into window.StudioI18n via StudioI18n.register().
 */
(() => {
  const READER_CATALOG = {
    // System speaker/role labels & fallbacks
    "Người kể chuyện": "Narrator",
    "Người kể": "Narrator",
    "Đám đông": "Crowd",
    "Vai phụ nam": "Male Extra",
    "Vai phụ nữ": "Female Extra",
    "Chưa rõ": "Unknown",

    // reader.js
    "Chương có đoạn thoại gắn nhầm vai người kể hệ thống (SYS_NARRATOR).":
      "This chapter has dialogue mistakenly assigned to the system narrator (SYS_NARRATOR).",
    "Chương có đoạn thoại gắn nhầm SYS_NARRATOR.":
      "This chapter has dialogue mistakenly assigned to SYS_NARRATOR.",
    "Có {count} đoạn thoại đang gắn SYS_NARRATOR.": {
      one: "{count} dialogue segment is assigned to SYS_NARRATOR.",
      other: "{count} dialogue segments are assigned to SYS_NARRATOR.",
    },
    "Sửa người nói chương này": "Repair speakers for this chapter",
    "Phát câu {index}": "Play line {index}",
    "Phát đúng đoạn này": "Play this segment",
    "Phát âm thanh chương": "Play chapter audio",
    "Chưa có âm thanh cho chương này": "No audio for this chapter yet",
    "Bắt đầu dự án sách nói đầu tiên": "Start your first audiobook project",
    "Bấm nút + Tạo ở cột trái để nhập tệp .epub hoặc .pdf có lớp văn bản (tối đa {maxUploadMb} MB). Tệp được xử lý cục bộ và không tự động gửi tới AI.":
      "Click + Create in the left column to import an .epub or text-layer .pdf file (up to {maxUploadMb} MB). Files are processed locally and are not sent to AI automatically.",
    "+ Tạo dự án mới": "+ New project",
    "Chưa chọn chương": "No chapter selected",
    "Chọn một chương ở cột bên trái để xem kịch bản bản dịch và nghe âm thanh.":
      "Select a chapter on the left to view the translated script and listen to audio.",
    "Đã dịch {translated}/{total} đoạn — hoàn tất bước 2 (Dịch) để xem đầy đủ bản dịch của chương này.":
      "Translated {translated}/{total} segments — complete Step 2 (Translate) to view the full translation for this chapter.",
    "Chưa có bản dịch cho chương này. Khung đọc chỉ hiển thị sau khi hoàn tất bước 2 (Dịch) để không trộn nguyên văn thô.":
      "No translation for this chapter yet. The reader only appears after Step 2 (Translate) completes so raw source text is never mixed in.",
    "Bản dịch chương chưa hoàn tất": "Chapter translation incomplete",
    "Chưa có bản dịch cho chương này": "No translation for this chapter yet",
    "Tạo sách nói": "Create audiobook",
    "Không tải được bản dịch chương": "Could not load chapter translation",
    "Đã xảy ra lỗi khi đọc kịch bản chương.": "An error occurred while reading the chapter script.",

    // player.js
    "Tạm dừng": "Pause",
    "Phát": "Play",
    "Phát / Tạm dừng": "Play / Pause",
    "Sách nói": "Audiobook",
    "Chưa chọn chương phát": "No chapter selected for playback",
    "Không phát được tệp MP3 này.": "Could not play this MP3 file.",
    "Tải MP3 chương hiện tại": "Download current chapter MP3",
    "Tải MP3 chương": "Download chapter MP3",
    "Tải tệp MP3 gộp": "Download merged MP3",
    "Tải MP3 gộp ({scope})": "Download merged MP3 ({scope})",
    "MP3 gộp · {scope}": "Merged MP3 · {scope}",
    "Toàn bộ truyện": "Entire book",

    // phase-translation.js
    "So sánh bản gốc và bản dịch": "Compare original and translation",
    "Thử lại": "Retry",
    "Bản gốc: ": "Original: ",
    "Bản dịch: ": "Translation: ",
    "Bản gốc": "Original",
    "Bản dịch": "Translation",
    "Chờ dịch lại": "Needs retranslation",
    "Chờ dịch": "Pending translation",
    "Chương đang bỏ qua.": "Chapter is currently skipped.",
    "Chưa phân tích — đang hiển thị nguyên văn.": "Not analyzed yet — showing original text.",
    "Phân tích chương chưa phủ hết nguyên văn.": "Chapter analysis does not cover the full original text yet.",
    "Chương chưa có nội dung văn bản.": "This chapter has no text content yet.",
    "Tiếng Việt": "Vietnamese",
    "Tiếng Anh": "English",
    "Tiếng Trung": "Chinese",
    "Tiếng Nhật": "Japanese",
    "Tiếng Hàn": "Korean",
    "Đoạn {start}–{end} / {total}": "Segments {start}–{end} / {total}",
    "Đã dịch {translated}/{total}": "Translated {translated}/{total}",
    "{count} cần dịch lại": {
      one: "{count} needs retranslation",
      other: "{count} need retranslation",
    },
    "Danh sách đoạn đối chiếu bản gốc và bản dịch": "List of original and translated segments",
    "Phân trang đối chiếu bản dịch": "Translation comparison pagination",
    "Trang trước": "Previous page",
    "Trang {page} / {totalPages} ({start}–{end} / {total})": "Page {page} / {totalPages} ({start}–{end} / {total})",
    "Trang sau": "Next page",
    "Thiếu kết nối API cục bộ. Hãy tải lại trang.": "Local API connection is missing. Please reload the page.",
    "Đang tải đối chiếu…": "Loading comparison…",
    "Nội dung chương vừa cập nhật.": "Chapter content was just updated.",
    "Phiên bản hoặc phạm vi dự án đã thay đổi. Hãy bấm Làm mới để đồng bộ.":
      "Project run or scope has changed. Click Refresh to sync.",
    "Không tải được đối chiếu bản dịch.": "Could not load translation comparison.",
    "Chọn hoặc tạo dự án để xem đối chiếu.": "Select or create a project to view the comparison.",
    "Chọn một chương để xem đối chiếu.": "Select a chapter to view the comparison.",

    // phase-voices.js
    "Chưa gán giọng": "No voice assigned",
    "Khác mô hình ({label})": "Different model ({label})",
    "Ngoài danh mục ({label})": "Not in catalog ({label})",
    "Bộ giọng đọc cục bộ chưa sẵn sàng. Hãy cấu hình trong Cài đặt → Giọng đọc & FFmpeg để nghe thử.":
      "Local TTS engine is not ready. Configure it in Settings → Voices & FFmpeg to preview voices.",
    "Vai này chưa được gán giọng đọc. Bấm «Gán giọng» để chọn giọng trước khi nghe thử.":
      "This role has no assigned voice yet. Click “Assign voice” to select one before previewing.",
    "Giọng đã gán thuộc mô hình bộ đọc khác. Bấm «Gán giọng» để chọn giọng của mô hình hiện tại.":
      "The assigned voice belongs to a different TTS model. Click “Assign voice” to select a voice for the current model.",
    "Giọng đã gán không còn trong danh mục hiện hành. Hãy chọn lại giọng khác.":
      "The assigned voice is no longer in the active catalog. Please choose another voice.",
    "Chưa thể nghe thử giọng này trên cấu hình bộ đọc hiện tại.":
      "This voice cannot be previewed with the current TTS configuration.",
    "Bộ giọng đọc cục bộ chưa sẵn sàng.": "Local TTS engine is not ready.",
    "Vai này chưa được gán giọng đọc.": "This role has no assigned voice yet.",
    "Giọng đã gán thuộc mô hình bộ đọc khác với mô hình hiện hành.":
      "The assigned voice belongs to a different TTS model than the active one.",
    "Giọng đã gán không có trong danh mục giọng hiện hành.":
      "The assigned voice is not in the active voice catalog.",
    "Chưa tìm thấy mẫu giọng OmniVoice trong thư mục giọng cục bộ.":
      "No OmniVoice voice samples found in the local voice folder.",
    "Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại.":
      "Could not create a voice preview sample. Click Retry to try again.",
    "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ.":
      "The local server did not return a valid preview audio path.",
    "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ.":
      "This browser does not support the local audio playback element.",
    "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại.":
      "Could not play the local voice sample. Click Retry to play again.",
    "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Bấm Thử lại để phát.":
      "The browser could not start playing the voice sample. Click Retry to play.",
    "Thu gọn thao tác giọng đọc của {name}": "Collapse voice actions for {name}",
    "Mở Nghe thử và đổi giọng cho {name}": "Open preview and voice actions for {name}",
    "Chọn để nghe thử hoặc đổi giọng cho {name}": "Select to preview or change voice for {name}",
    "Giữ khi chạy lại": "Keep on rerun",
    "Giữ nguyên giọng này khi chạy lại bước 3. Gán giọng":
      "Keep this voice when rerunning Step 3 (Assign Voices)",
    "Đang nạp mẫu… · Hủy": "Loading sample… · Cancel",
    "Đang tạo mẫu… · Hủy": "Generating sample… · Cancel",
    "Hủy nghe thử giọng của {name}": "Cancel voice preview for {name}",
    "Dừng nghe thử": "Stop preview",
    "Dừng nghe thử giọng của {name}": "Stop voice preview for {name}",
    "Thử lại nghe thử": "Retry preview",
    "Thử lại nghe thử giọng của {name}": "Retry voice preview for {name}",
    "Nghe thử": "Preview",
    "Nghe thử giọng của {name}": "Preview voice for {name}",
    "Đổi giọng": "Change voice",
    "Đổi giọng cho {name}": "Change voice for {name}",
    "Gán giọng": { one: "Assign voice", other: "Assign voices" },
    "Gán giọng cho {name}": "Assign voice for {name}",
    "Đang tải tệp mẫu giọng đọc cục bộ…": "Loading local voice sample…",
    "Đang tổng hợp câu mẫu tiếng Việt ngắn bằng giọng thật cục bộ…":
      "Synthesizing a short Vietnamese sample with the local voice…",
    "Đang phát mẫu giọng gốc: {voice}": "Playing reference voice sample: {voice}",
    "Đang phát câu mẫu cục bộ: {voice}": "Playing local voice sample: {voice}",
    "Dàn vai & giọng đọc": "Cast & Voices",
    "Chọn ảnh đại diện từng nhân vật để nghe thử giọng thật cục bộ hoặc đổi giọng.":
      "Select a character avatar to preview their local voice or change voices.",
    "Chọn ảnh đại diện từng nhân vật để nghe thử hoặc đổi giọng. Giọng nhân vật tự đồng bộ ở mọi tập.":
      "Select a character avatar to preview or change voices. Character voices stay synced across all volumes.",
    "Cài mô hình giọng đọc": "Install voice model",
    "Danh sách nhân vật và người kể chuyện đã gán giọng":
      "List of characters and narrator with assigned voices",
    "Đang đồng bộ…": "Syncing…",
    "Đang tải danh sách nhân vật và giọng đọc cho phạm vi hiện tại…":
      "Loading cast and voices for the current scope…",
    "{assigned}/{total} vai đã gán giọng": {
      one: "{assigned}/{total} role assigned",
      other: "{assigned}/{total} roles assigned",
    },
    "Chưa sẵn sàng nghe thử cục bộ: {error} Hãy kiểm tra Cài đặt → Giọng đọc & FFmpeg.":
      "Local preview is not ready: {error} Check Settings → Voices & FFmpeg.",
    "Bộ giọng đọc cục bộ chưa sẵn sàng nên tính năng Nghe thử đang tạm tắt. Bạn vẫn có thể xem danh sách vai hoặc mở Cài đặt để thiết lập bộ đọc.":
      "The local TTS engine is not ready, so Preview is temporarily disabled. You can still browse roles or open Settings to set up the engine.",
    "Chưa có nhân vật hoặc người kể chuyện trong phạm vi hiện tại.":
      "No characters or narrator in the current scope yet.",

    // Sakuga shadow DOM adapters (sakuga-core.js / sakuga-slider.js)
    "Hoàn tất ✓": "Done ✓",
    "Đang tải": "Loading",
    "Đóng thông báo": "Dismiss",
    "Thẻ": "Tabs",
    "Thanh trượt": "Slider",

    // Multilingual reader, player, sentence editing & single-voice panel
    "Bản đọc": "Reading text",
    "Chế độ đọc nguyên tác — giữ nguyên chính tả và chữ viết gốc.":
      "Original reading mode — preserves original spelling and script.",
    "Chưa sẵn sàng kịch bản nguyên tác": "Original script not ready yet",
    "Hoàn tất bước 1 (Phân tích) để chia câu và phân vai cho chương này ở chế độ đọc nguyên tác.":
      "Complete Step 1 (Analyze) to segment lines and detect speakers for this chapter in original reading mode.",
    "Tải MP3 chương ({language})": "Download chapter MP3 ({language})",
    "Tải MP3 gộp · {language} ({scope})": "Download merged MP3 · {language} ({scope})",
    "MP3 gộp · {language} · {scope}": "Merged MP3 · {language} · {scope}",
    "Bản xuất trước": "Previous export",
    "Bản xuất trước · {language}": "Previous export · {language}",
    "Bản xuất trước · {language} · {scope}": "Previous export · {language} · {scope}",
    "Bản xuất trước · {scope}": "Previous export · {scope}",
    "Tải bản xuất trước": "Download previous export",
    "Tải bản xuất trước ({language})": "Download previous export ({language})",
    "Chỉnh sửa nội dung câu": "Edit sentence text",
    "Nội dung câu không được để trống.": "Sentence text cannot be empty.",
    "Đang lưu…": "Saving…",
    "Lưu câu": "Save line",
    "Hủy": "Cancel",
    "Sửa câu": "Edit line",
    "Nghe thử câu": "Preview line",
    "Nghe câu đã sửa": "Preview edited line",
    "Đang tạo mẫu…": "Generating preview…",
    "Dừng nghe câu": "Stop line preview",
    "Đã sửa tay": "Edited",
    "Cần xem lại": "Needs review",
    "Cần tạo lại": "Needs rebuild",
    "Nguyên tác của câu này đã thay đổi sau lần sửa tay. Chọn giữ bản sửa hoặc nhận bản dịch mới.":
      "The original sentence changed after your manual edit. Choose to keep your edit or accept the new translation.",
    "Bản dịch mới: {text}": "New translation: {text}",
    "Giữ bản sửa": "Keep my edit",
    "Nhận bản dịch mới": "Accept new translation",
    "Đã giữ bản sửa tay cho câu này.": "Kept your manual edit for this line.",
    "Đã áp dụng bản dịch mới cho câu này.": "Applied the new translation for this line.",
    "Đã lưu câu đã sửa. Chương được đánh dấu Cần tạo lại audio.":
      "Saved edited line. Chapter marked as needing audio rebuild.",
    "Nội dung chương vừa thay đổi. Đang đồng bộ lại trước khi lưu.":
      "Chapter content just changed. Syncing before saving.",
    "Không thể cập nhật câu này.": "Could not update this line.",
    "Chưa có nội dung để nghe thử câu này.": "No text available to preview for this line.",
    "Không thể tạo âm thanh nghe thử cho câu này.": "Could not generate preview audio for this line.",
    "Không phát được âm thanh nghe thử của câu này.": "Could not play preview audio for this line.",
    "Trình duyệt không thể phát âm thanh nghe thử câu này.": "Browser could not play preview audio for this line.",
    "Đủ quyền bán": "Commercial ready",
    "Chưa xác minh quyền bán": "Commercial rights unverified",
    "Dùng một giọng cho cả cuốn": "Use one voice for the whole book",
    "Chỉ hiển thị giọng đã xác minh quyền thương mại. Bạn có thể nghe thử đoạn thoại trước khi xác nhận thay toàn bộ vai.":
      "Shows only commercially verified voices. Preview a dialogue sample before confirming replacing all roles.",
    "Chọn một giọng đọc cho toàn bộ vai trong bản ngôn ngữ này. Nghe thử đoạn thoại trước khi áp dụng.":
      "Choose one voice for all roles in this language edition. Preview a dialogue sample before applying.",
    "Chọn giọng dùng cho cả cuốn": "Choose voice for the whole book",
    "Chưa có giọng đủ quyền bán": "No commercially verified voice available",
    "Chưa có giọng trong danh mục": "No voice in catalog",
    "Nghe thử đoạn thoại": "Preview dialogue",
    "Dùng cho cả cuốn": "Apply to whole book",
    "Chưa có giọng cục bộ nào được xác minh quyền thương mại cho ngôn ngữ này.":
      "No local voice has verified commercial rights for this language yet.",
    "Bộ đọc bản này": "Edition engine",
    "Bộ đọc cho bản ngôn ngữ hiện tại": "Voice engine for this language edition",
    "Tự động ({engine})": "Auto ({engine})",
    "Tự động (theo ứng dụng)": "Auto (app default)",
  };

  if (typeof window !== "undefined" && window.StudioI18n && typeof window.StudioI18n.register === "function") {
    window.StudioI18n.register(READER_CATALOG);
  }
})();
