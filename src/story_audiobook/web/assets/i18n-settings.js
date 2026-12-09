"use strict";

/*
 * StoryAudiobook Studio UI English catalog: Settings, TTS Installer, Run & Auxiliary Dialogs.
 * Canonical Vietnamese source templates are registered as stable msgids.
 */
(() => {
  const globalObj = typeof window !== "undefined" ? window : globalThis;
  const api = globalObj && globalObj.StudioI18n;
  if (!api || typeof api.register !== "function") return;

  api.register({
    // Default AI consent & cost notices (matches i18n-workspace.js)
    "Văn bản các chương đã chọn sẽ được gửi tới máy chủ AI ở các bước có dùng AI (1. Phân tích, 2. Dịch, và tuỳ chọn 3. Gán giọng bằng AI). Các bước 4. Tạo audio và 5. Ghép audio chạy hoàn toàn cục bộ trên máy.":
      "Text from the selected chapters will be sent to the AI server for AI-powered steps (1. Analyze, 2. Translate, and optionally 3. AI voice assignment). Steps 4. Synthesize audio and 5. Merge audio run entirely locally on your machine.",
    "Các yêu cầu gửi tới máy chủ AI có thể phát sinh chi phí theo biểu giá nhà cung cấp của bạn.":
      "Requests sent to the AI server may incur charges according to your provider's pricing.",

    // Upload / Import / Append volume
    "Chỉ hỗ trợ tệp định dạng .epub hoặc .pdf.": "Only .epub or .pdf files are supported.",
    "Chưa xác định được dự án để thêm tập.": "No project selected to add a volume.",
    'Đang nhập "{name}"…': 'Importing "{name}"…',
    'Đang thêm tập từ "{name}"…': 'Adding volume from "{name}"…',
    'Đã tạo dự án "{title}".': 'Created project "{title}".',
    'Đã thêm tập mới vào "{title}".': 'Added a new volume to "{title}".',
    "Không thể nhập tệp sách.": "Could not import book file.",

    // Consent dialog (dynamic)
    "Phiên bản #{run}": "Version #{run}",
    "Chạy riêng bước: {phase} (chạy lại)": "Run single step: {phase} (re-run)",
    "Chạy riêng bước: {phase}": "Run single step: {phase}",
    "{phase} → tiếp tục tới bước 5": "{phase} → continue to step 5",
    "Tiếp tục qua 5 bước Studio": "Continue through all 5 Studio steps",
    "(chưa rõ)": "(unknown)",

    // Uncertain retry dialog (dynamic)
    "Dự án: {name}": "Project: {name}",
    "Máy chủ: {endpoint}": "Server: {endpoint}",
    "Mô hình: {model}": "Model: {model}",
    "{phase} · {kind} (chương #{chapter})": "{phase} · {kind} (chapter #{chapter})",
    "{phase} · {kind}": "{phase} · {kind}",

    // Run operations, pause, folder & bootstrap toasts
    "Tất cả các bước trong phạm vi này đã hoàn tất.": "All steps in this scope are already complete.",
    "Đã bắt đầu xử lý sách nói…": "Started processing the audiobook…",
    "Không thể khởi chạy tác vụ.": "Could not start the task.",
    "Đã gửi yêu cầu tạm dừng tại điểm an toàn.": "Requested pause at a safe checkpoint.",
    "Không thể tạm dừng tác vụ.": "Could not pause the task.",
    "Chưa chọn dự án để mở thư mục MP3.": "No project selected to open the MP3 folder.",
    "Đã mở thư mục MP3 cục bộ.": "Opened the local MP3 folder.",
    "Không thể mở thư mục MP3 cục bộ.": "Could not open the local MP3 folder.",
    "Đã chuyển sang phiên bản #{run}.": "Switched to version #{run}.",
    "Không thể kết nối máy chủ web cục bộ.": "Could not connect to the local web server.",

    // TTS model installer progress, states & messages
    "Đang tải mô hình giọng đọc về máy…": "Downloading voice model to this computer…",
    "Đang chuẩn bị thành phần chạy cục bộ…": "Preparing local runtime components…",
    "Đang kiểm tra tệp mô hình đã tải…": "Verifying downloaded model files…",
    "Đang hoàn tất thiết lập mô hình…": "Finalizing model setup…",
    "Đã hoàn tất cài đặt mô hình giọng đọc.": "Voice model installation complete.",
    "Đang tải và thiết lập mô hình {engine} trên máy cục bộ…":
      "Downloading and setting up the {engine} model locally…",
    "Đang tải và thiết lập mô hình giọng đọc trên máy cục bộ…":
      "Downloading and setting up the voice model locally…",
    "Studio sẽ tải và cài trên máy này.": "Studio will download and install it on this computer.",
    "Mất kết nối khi theo dõi quá trình cài mô hình giọng đọc. Kiểm tra mạng hoặc máy chủ rồi thử lại.":
      "Lost connection while tracking voice model installation. Check your network or server and try again.",
    "Đã cài xong mô hình {engine}.": "Finished installing the {engine} model.",
    "{percent}% · {downloaded} / {total}": "{percent}% · {downloaded} / {total}",
    "{percent}% · {total}": "{percent}% · {total}",
    "Đã tải {downloaded} (ước tính ~{estimated})": "Downloaded {downloaded} (est. ~{estimated})",
    "Đã tải {downloaded}…": "Downloaded {downloaded}…",
    "Đang tải xuống (ước tính ~{estimated})…": "Downloading (est. ~{estimated})…",
    "Đang tải xuống và cài đặt…": "Downloading and installing…",
    "Đang cài {engine}…": "Installing {engine}…",
    "Đang cài…": "Installing…",
    "Đang cài mô hình giọng đọc": "Installing voice model",
    "Tiến độ cài mô hình {engine}": "Installation progress for {engine} model",
    "Tiến độ cài mô hình giọng đọc": "Voice model installation progress",
    "Thử cài lại {engine}": "Retry installing {engine}",
    "Thử cài lại": "Retry install",
    "Cài mô hình giọng đọc thất bại": "Voice model installation failed",
    "Không thể cài mô hình {engine}. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại.":
      "Could not install the {engine} model. Check your network connection or disk space and try again.",
    "Không thể cài mô hình giọng đọc. Kiểm tra kết nối mạng hoặc dung lượng ổ đĩa rồi thử lại.":
      "Could not install the voice model. Check your network connection or disk space and try again.",
    "Cài {engine}": "Install {engine}",
    "Cài mô hình giọng đọc": "Install voice model",
    "Mô hình giọng đọc": "Voice model",
    "Chưa thể cài tự động mô hình {engine}. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.":
      "Automatic installation is unavailable for the {engine} model. Check Settings → Voices & FFmpeg.",
    "Chưa thể cài tự động mô hình giọng đọc. Kiểm tra mục Cài đặt → Giọng đọc & FFmpeg.":
      "Automatic voice model installation is unavailable. Check Settings → Voices & FFmpeg.",
    "Mở Cài đặt → Giọng đọc & FFmpeg": "Open Settings → Voices & FFmpeg",
    "Cài đặt — StoryAudiobook": "Settings — StoryAudiobook",
    "Cần bổ sung dữ liệu giọng": "Additional voice data required",
    "Chưa đủ dữ liệu giọng": "Incomplete voice data",
    "Mô hình giọng đọc đã sẵn sàng": "Voice model is ready",
    "Đã cài xong mô hình {engine} và sẵn sàng sử dụng.":
      "The {engine} model is installed and ready to use.",
    "Đã cài xong mô hình giọng đọc và sẵn sàng sử dụng.":
      "The voice model is installed and ready to use.",

    // Role / Voice assignment dialog (dynamic)
    "Cài mô hình giọng đọc trên máy để chọn giọng cho vai này, hoặc bấm Hủy để đóng.":
      "Install a local voice model to choose a voice for this role, or click Cancel to close.",
    "Chọn giọng đọc cục bộ rồi bấm Lưu giọng để áp dụng, hoặc Hủy để đóng.":
      "Choose a local voice and click Save voice to apply, or Cancel to close.",
    "Chưa nạp danh mục giọng — bấm 'Nạp lại danh mục'":
      "Voice catalog not loaded — click 'Reload catalog'",
    "Đổi giọng · {role}": "Change voice · {role}",
    "Gán giọng · {role}": "Assign voice · {role}",
    "Đổi sang giọng mới sẽ đánh dấu cần tạo lại MP3 cho {count} chương có vai này.": {
      one: "Switching to a new voice will mark {count} chapter using this role to regenerate its MP3.",
      other: "Switching to a new voice will mark {count} chapters using this role to regenerate their MP3s.",
    },
    "Giọng này dùng cho nhân vật ở mọi tập.":
      "This voice is used for this character across all volumes.",
    "Chỉ bật/tắt khoá giọng không làm cũ MP3 hiện có.":
      "Toggling voice lock alone will not invalidate existing MP3s.",
    "Đã nạp {count} giọng đọc cục bộ.": {
      one: "Loaded {count} local voice.",
      other: "Loaded {count} local voices.",
    },
    "Không nạp được danh mục giọng.": "Could not load the voice catalog.",
    "Hãy nạp danh mục và chọn một giọng hợp lệ trước khi lưu.":
      "Please load the catalog and choose a valid voice before saving.",
    "Đã cập nhật giọng đọc cho {role}.": "Updated voice for {role}.",
    "Không lưu được giọng đọc.": "Could not save the voice.",

    // Settings dialog: dynamic hints, badges, usage stats, probes & status messages
    "Dự án: {title}": "Project: {title}",
    "Đã lưu trong Credential Manager": "Saved in Credential Manager",
    "Đã có khóa — để trống để giữ nguyên": "Key saved — leave blank to keep current",
    "Chưa lưu khóa": "No key saved",
    "Nhập khóa API (tùy chọn với máy chủ cục bộ)": "Enter API key (optional for local servers)",
    "Dự án đang dùng cấu hình AI riêng.": "This project uses its own AI configuration.",
    "Đang kế thừa mặc định toàn máy.": "Inheriting machine-wide defaults.",
    "Dự án chưa có cấu hình AI.": "This project has no AI configuration yet.",
    "Áp dụng làm mặc định cho dự án mới.": "Applied as the default for new projects.",
    "Dự án đang chạy nền. Tạm dừng nếu muốn đổi cấu hình riêng, hoặc chọn Mặc định toàn máy.":
      "This project has a background job running. Pause it to edit project settings, or switch to Machine default.",
    "Vào: {incoming} · Ra: {outgoing} · Tổng: {total}":
      "In: {incoming} · Out: {outgoing} · Total: {total}",
    " · {count} yêu cầu thiếu số liệu": {
      one: " · {count} request missing usage data",
      other: " · {count} requests missing usage data",
    },
    "Đã cập nhật trạng thái (giữ nguyên các ô bạn đang sửa).":
      "Status refreshed (your unsaved edits were kept).",
    "Không tải được cấu hình hiện tại.": "Could not load current settings.",
    "Đang lưu cài đặt…": "Saving settings…",
    "Đã lưu cài đặt.": "Settings saved.",
    "Đã lưu cài đặt. Địa chỉ AI mới sẽ yêu cầu xác nhận gửi dữ liệu trước khi chạy.":
      "Settings saved. The new AI endpoint will require data-sharing confirmation before running.",
    "Không thể lưu cài đặt.": "Could not save settings.",
    "Nhập đường dẫn thư mục bộ giọng trước khi tự nhận diện.":
      "Enter a voice bundle folder path before auto-detecting.",
    "Đang quét thư mục bộ giọng…": "Scanning voice bundle folder…",
    "Không nhận diện được thư mục bộ giọng.": "Could not detect the voice bundle folder.",
    "Đang gửi yêu cầu kiểm tra ngắn tới máy chủ AI…":
      "Sending a quick test request to the AI server…",
    "Kiểm tra kết nối AI thất bại.": "AI connection check failed.",
    "Đang kiểm tra bộ giọng đọc cục bộ…": "Checking local voice engine…",
    "Kiểm tra bộ đọc thất bại.": "Voice engine check failed.",
    "Đang kiểm tra FFmpeg và bộ mã hoá libmp3lame…":
      "Checking FFmpeg and the libmp3lame encoder…",
    "Kiểm tra FFmpeg thất bại.": "FFmpeg check failed.",
    "Không tự tìm thấy bộ giọng {engine} trong thư mục runtime mặc định.":
      "Could not find the {engine} voice runtime in the default runtime folder.",
    "Đã điền đường dẫn mặc định cho {engine}. Bấm Lưu cài đặt để áp dụng.":
      "Filled default paths for {engine}. Click Save settings to apply.",

    // OmniVoice grouped add/edit/delete voice library & dialogs (dynamic)
    "Thêm giọng": "Add voice",
    "Sửa giọng": "Edit voice",
    "Xóa giọng": "Delete voice",
    "Trung tính": "Neutral",
    "Vui": "Happy",
    "Buồn": "Sad",
    "Giận": "Angry",
    "Chưa chọn tệp âm thanh": "No audio file chosen",
    "Chưa chọn tệp (tùy chọn)": "No file chosen (optional)",
    "Giữ nguyên mẫu hiện có": "Keep existing clips",
    "Sẽ gỡ mẫu hiện có": "Existing clip will be removed",
    "Tối đa {max} tệp Trung tính (đã chọn {count})": "Up to {max} Neutral files ({count} selected)",
    "Đã chọn {count} tệp (mẫu chính: {first})": {
      one: "{count} file chosen (primary: {first})",
      other: "{count} files chosen (primary: {first})",
    },
    "Bỏ chọn tệp {emotion}": "Clear {emotion} file selection",
    "Định dạng không hỗ trợ: {name}": "Unsupported format: {name}",
    "Hãy nhập tên giọng đọc.": "Please enter a voice name.",
    "Hãy chọn ít nhất 1 tệp âm thanh Trung tính.": "Please choose at least 1 Neutral audio file.",
    "Chỉ được chọn tối đa {max} tệp Trung tính (bạn đã chọn {count}).":
      "You can select at most {max} Neutral files ({count} selected).",
    "Chưa có thay đổi nào để lưu.": "No changes to save.",
    "Tệp «{name}» ({emotion}) không thuộc định dạng hỗ trợ (WAV, MP3, M4A, FLAC, OGG).":
      "File \"{name}\" ({emotion}) is not a supported audio format (WAV, MP3, M4A, FLAC, OGG).",
    "Đang kiểm tra và lưu các tệp âm thanh…": "Validating and saving audio files…",
    "Đang cập nhật giọng OmniVoice…": "Updating OmniVoice voice…",
    "Đang lưu…": "Saving…",
    "Đang xóa…": "Deleting…",
    "Lưu thay đổi": "Save changes",
    "Sửa giọng OmniVoice": "Edit OmniVoice voice",
    "Đổi tên, chọn mẫu Trung tính chính hoặc cập nhật mẫu âm thanh mà không cần tải lại tệp giữ nguyên.":
      "Rename, pick the primary Neutral clip, or update audio clips without re-uploading unchanged files.",
    "Hỗ trợ WAV (và MP3, M4A, FLAC, OGG khi có FFmpeg), 1–20 giây mỗi tệp; tối đa 8 tệp Trung tính.":
      "Supports WAV (plus MP3, M4A, FLAC, OGG with FFmpeg), 1–20 seconds per clip; up to 8 Neutral files.",
    "Hiện có {count} mẫu. Chọn tệp mới (1–8 tệp) sẽ thay các mẫu Trung tính hiện có.": {
      one: "Currently {count} clip. Choosing new files (1–8) replaces the existing Neutral clip.",
      other: "Currently {count} clips. Choosing new files (1–8) replaces the existing Neutral clips.",
    },
    "Hiện có {count} mẫu": {
      one: "Currently {count} clip",
      other: "Currently {count} clips",
    },
    "Chưa có mẫu (dùng Trung tính)": "No clip yet (falls back to Neutral)",
    "Mẫu Trung tính #{index} (mẫu chính hiện tại)": "Neutral clip #{index} (current primary)",
    "Mẫu Trung tính #{index}": "Neutral clip #{index}",
    "Tệp Trung tính mới đầu tiên sẽ làm mẫu chính.":
      "The first newly selected Neutral file will become the primary clip.",
    "Chọn mẫu chính trong {count} mẫu hiện có khi không tải tệp mới.": {
      one: "Choose the primary clip from {count} existing clip when not uploading new files.",
      other: "Choose the primary clip from {count} existing clips when not uploading new files.",
    },
    "Không thể thêm giọng OmniVoice.": "Could not add OmniVoice voice.",
    "Không thể cập nhật giọng OmniVoice.": "Could not update OmniVoice voice.",
    "Không thể xóa giọng OmniVoice.": "Could not delete OmniVoice voice.",
    "Đã thêm giọng «{label}» vào thư viện OmniVoice.":
      "Added voice \"{label}\" to the OmniVoice library.",
    "Đã cập nhật giọng «{label}» trong thư viện OmniVoice.":
      "Updated voice \"{label}\" in the OmniVoice library.",
    "Đã xóa giọng «{label}» khỏi thư viện OmniVoice.":
      "Deleted voice \"{label}\" from the OmniVoice library.",
    "Đã thêm giọng «{label}» vào thư viện OmniVoice ({count} giọng).": {
      one: "Added voice \"{label}\" to the OmniVoice library ({count} voice).",
      other: "Added voice \"{label}\" to the OmniVoice library ({count} voices).",
    },
    "{count} giọng": {
      one: "{count} voice",
      other: "{count} voices",
    },
    "{count} mẫu": {
      one: "{count} clip",
      other: "{count} clips",
    },
    "Chưa có": "Not set",
    "{emotion}: {count} mẫu": {
      one: "{emotion}: {count} clip",
      other: "{emotion}: {count} clips",
    },
    "{emotion}: Chưa có": "{emotion}: Not set",
    "Chọn giọng đọc để xem chi tiết, nghe thử, sửa hoặc xóa.":
      "Select a voice to view details, preview, edit, or delete.",
    "Đang tải chi tiết giọng mẫu…": "Loading voice details…",
    "Không tải được chi tiết giọng mẫu.": "Could not load voice details.",
    "Mẫu Trung tính đầu tiên là giọng chính; cảm xúc chưa có mẫu sẽ dùng Trung tính.":
      "The first Neutral clip is the primary voice; missing emotions fall back to Neutral.",
    "Mẫu Trung tính đầu tiên là giọng chính khi đọc.":
      "The first Neutral clip is the primary reading voice.",
    "Giọng mẫu này chỉ hỗ trợ nghe thử và chưa thể chỉnh sửa hoặc xóa từ giao diện.":
      "This voice sample is preview-only and cannot be edited or deleted here.",
    "Sửa giọng {name}": "Edit voice {name}",
    "Xóa giọng {name}": "Delete voice {name}",
    "Giọng này đã thay đổi ở nơi khác. Danh sách đã được làm mới — hãy kiểm tra rồi thử lại.":
      "This voice changed elsewhere. The list has been refreshed — please review and try again.",
    "Tạo giọng cục bộ với 1–8 tệp Trung tính; Vui, Buồn, Giận là tùy chọn.":
      "Create a local voice with 1–8 Neutral clips; Happy, Sad, and Angry are optional.",
    "Chưa có giọng OmniVoice nào. Bấm «Thêm giọng» để thêm mới.":
      "No OmniVoice voices yet. Click \"Add voice\" to add one.",

    // Settings Voice Library, Preload, Preview & Read-Only TTS Check
    "Thư viện giọng đọc": "Voice library",
    "Thư viện giọng đọc — {engine}": "Voice library — {engine}",
    "Đang nạp danh sách giọng đọc {engine}…": "Loading {engine} voice list…",
    "Đang nạp…": "Loading…",
    "Hiện có {count} giọng đọc {engine}. Chọn giọng rồi bấm Nghe thử.": {
      one: "{count} {engine} voice available. Select a voice and click Preview.",
      other: "{count} {engine} voices available. Select a voice and click Preview.",
    },
    "Chưa có giọng đọc nào cho {engine}.": "No voices available for {engine} yet.",
    "Chưa có giọng mẫu OmniVoice nào. Bấm «Thêm giọng» bên dưới để thêm giọng cục bộ.":
      "No OmniVoice samples yet. Click \"Add voice\" below to add a local voice.",
    "Chưa có giọng mẫu OmniVoice nào. Bấm «Thêm giọng» để thêm giọng cục bộ.":
      "No OmniVoice samples yet. Click \"Add voice\" to add a local voice.",
    "Thêm giọng cục bộ cho OmniVoice.": "Add a local voice for OmniVoice.",
    "Chưa tải được danh sách giọng đọc {engine} (máy chủ cục bộ đang ngoại tuyến hoặc gặp lỗi).":
      "Could not load the {engine} voice list (local server is offline or returned an error).",
    "Thử nạp lại": "Retry",
    "Danh sách giọng đọc {engine}": "{engine} voice list",
    "Nghe thử": "Preview",
    "Nghe thử giọng {name}": "Preview voice {name}",
    "Đang chuẩn bị…": "Preparing…",
    "Đang tạo mẫu nghe thử cho giọng {name}…": "Preparing preview for voice {name}…",
    "Dừng nghe thử": "Stop preview",
    "Dừng nghe thử giọng {name}": "Stop preview for voice {name}",
    "Thử lại nghe thử": "Retry preview",
    "Thử lại nghe thử giọng {name}": "Retry preview for voice {name}",
    "Đang phát mẫu giọng: {name}": "Playing voice preview: {name}",
    "Đang phát mẫu giọng: {name} (mẫu cục bộ)": "Playing voice preview: {name} (local sample)",
    "Đang phát mẫu giọng: {name} (tổng hợp cục bộ)": "Playing voice preview: {name} (local synthesis)",
    "Mẫu nghe thử đã sẵn sàng: {name}": "Voice preview ready: {name}",
    "Dừng": "Stop",
    "Trình phát mẫu nghe thử giọng {name}": "Preview audio player for voice {name}",
    "Hãy chọn một giọng đọc trong danh sách trước khi nghe thử.":
      "Select a voice from the list before previewing.",
    "Không thể tạo mẫu nghe thử giọng đọc. Bấm Thử lại để kiểm tra lại.":
      "Could not create a voice preview sample. Click Retry to try again.",
    "Máy chủ cục bộ không trả về đường dẫn âm thanh nghe thử hợp lệ.":
      "The local server did not return a valid preview audio path.",
    "Trình duyệt không hỗ trợ phần tử phát âm thanh cục bộ.":
      "This browser does not support the local audio playback element.",
    "Không phát được tệp mẫu giọng đọc cục bộ. Bấm Thử lại để phát lại.":
      "Could not play the local voice sample. Click Retry to play again.",
    "Trình duyệt không thể bắt đầu phát mẫu giọng đọc. Dùng trình phát bên dưới hoặc bấm Thử lại.":
      "Browser could not start playback automatically. Use the audio player below or click Retry.",
    "Đang kiểm tra danh mục và cấu hình {engine} (chỉ đọc)…":
      "Checking {engine} catalog and configuration (read-only)…",
    "Đã kiểm tra {engine}: tìm thấy {count} giọng đọc cục bộ. Bấm «Nghe thử» để nghe trực tiếp.": {
      one: "Checked {engine}: found {count} local voice. Click \"Preview\" to listen directly.",
      other: "Checked {engine}: found {count} local voices. Click \"Preview\" to listen directly.",
    },
    "Tìm thấy {count} giọng đọc {engine}, nhưng cấu hình runtime/mô hình cục bộ chưa đầy đủ. Kiểm tra mục cài đặt mô hình hoặc đường dẫn Nâng cao.": {
      one: "Found {count} {engine} voice, but local runtime/model paths are incomplete. Check model installation or Advanced paths.",
      other: "Found {count} {engine} voices, but local runtime/model paths are incomplete. Check model installation or Advanced paths.",
    },
    "Đã kiểm tra {engine}: chưa tìm thấy giọng đọc nào trong danh mục cục bộ.":
      "Checked {engine}: no voices found in the local catalog yet.",
    "Chưa kiểm tra được danh mục giọng đọc {engine}: {detail}":
      "Could not check the {engine} voice catalog: {detail}",
    "Đã cập nhật theo phiên bản #{run}. Bản nháp chưa lưu của phiên bản trước không được áp dụng sang phiên bản mới.":
      "Refreshed to run #{run}. Unsaved edits from the previous run were not carried over.",
    "Cài đặt dự án đã chuyển phiên bản. Hãy bấm Làm mới trước khi lưu.":
      "Project settings switched to another run. Click Refresh before saving.",
    "eSpeak NG chạy cục bộ hoàn toàn trên CPU (không cần GPU/CUDA hay bộ nhớ đệm VieNeu), hỗ trợ giọng formant tiếng Anh Mỹ (en-US) và Quan thoại (cmn/zh). Dùng cho nghe cá nhân; chưa xác minh quyền thương mại mặc định.":
      "eSpeak NG runs locally on CPU only (no GPU/CUDA or VieNeu cache needed), with US English (en-US) and Mandarin (cmn/zh) formant voices. Intended for personal listening; commercial rights are unverified by default.",
    "Supertonic 3 chạy cục bộ trên CPU cho tiếng Anh (không cần GPU/CUDA hay bộ nhớ đệm VieNeu; không hỗ trợ Quan thoại). Quyền thương mại chỉ áp dụng cho giọng mẫu đăng ký trong gói chính thức, không mặc định cho mọi tệp thủ công.":
      "Supertonic 3 runs locally on CPU for English (no GPU/CUDA or VieNeu cache needed; Mandarin is not supported). Commercial entitlement applies only to registered presets in the official bundle, not arbitrary manual files.",

    // Multilingual Edition & Single-Voice Dialog handlers in app.js (post-refreshStatus)
    "Đọc nguyên tác": "Read original",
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
    "Bản ngôn ngữ hoặc phiên bản đã thay đổi. Đang đồng bộ lại…":
      "Edition or run has changed. Reloading latest state…",
    "Đã chuyển sang bản {language}.": "Switched to {language} edition.",
    "Đã chuyển mục đích bản này sang Để bán.": "Switched this edition's purpose to Commercial.",
    "Đã chuyển mục đích bản này sang Nghe cá nhân.": "Switched this edition's purpose to Personal listening.",
    "Hãy nhập mã ngôn ngữ BCP47 hợp lệ (ví dụ: fr, ar, pt-BR, en-GB, zh-Hant).":
      "Enter a valid BCP47 language code (for example: fr, ar, pt-BR, en-GB, zh-Hant).",
    "Hãy chọn ngôn ngữ gốc của tập trước khi xác nhận.":
      "Please choose a source language for this volume before confirming.",
    "Đã xác nhận ngôn ngữ gốc: {language}.": "Confirmed source language: {language}.",
  });
})();
