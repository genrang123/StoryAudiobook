"use strict";

/*
 * StoryAudiobook Local OmniVoice Batch Create Module (assets/omni-batch.js)
 *
 * Ordinary local script providing batch creation of multiple distinct named
 * OmniVoice speakers using the existing POST /api/tts/omnivoice/voices endpoint.
 * Supports both native multi-file audio selection (one speaker per file stem)
 * and native parent directory selection (each immediate speaker subfolder
 * supplies neutral/neutral-2/... + optional happy/sad/angry clips, including
 * localized Vietnamese names).
 */
(() => {
  const globalObj = typeof window !== "undefined" ? window : globalThis;
  if (!globalObj) return;

  const MAX_VOICE_NAME_CHARS = 80;
  const MAX_NEUTRAL_SAMPLES = 8;
  const MAX_AUDIO_PART_BYTES = 16 * 1024 * 1024;
  const MAX_MULTIPART_REQUEST_BYTES = 4 * MAX_AUDIO_PART_BYTES + 1024 * 1024;
  const SUPPORTED_EXT_RE = /\.(wav|mp3|m4a|flac|ogg)$/i;
  const AUDIO_ACCEPT = ".wav,.mp3,.m4a,.flac,.ogg,audio/wav,audio/mpeg,audio/mp4,audio/flac,audio/ogg";
  const OPTIONAL_EMOTIONS = ["happy", "sad", "angry"];
  const WINDOWS_FORBIDDEN_RE = /[<>:"/\\|?*]/;
  const WINDOWS_RESERVED_NAMES = new Set([
    "CON",
    "PRN",
    "AUX",
    "NUL",
    "CONIN$",
    "CONOUT$",
    "COM1",
    "COM2",
    "COM3",
    "COM4",
    "COM5",
    "COM6",
    "COM7",
    "COM8",
    "COM9",
    "LPT1",
    "LPT2",
    "LPT3",
    "LPT4",
    "LPT5",
    "LPT6",
    "LPT7",
    "LPT8",
    "LPT9",
    "COM\u00b9",
    "COM\u00b2",
    "COM\u00b3",
    "LPT\u00b9",
    "LPT\u00b2",
    "LPT\u00b3",
  ]);
  const IGNORED_SYSTEM_FILES = new Set([
    "thumbs.db",
    "desktop.ini",
    "voice.json",
    "readme.txt",
    "readme.md",
  ]);

  let UNICODE_CTRL_RE = null;
  try {
    UNICODE_CTRL_RE = new RegExp("[\\u0000-\\u001F\\u007F\\p{Cc}\\p{Cf}]", "u");
  } catch (_err) {
    UNICODE_CTRL_RE = /[\u0000-\u001F\u007F]/;
  }

  // Register batch-only VI -> EN strings with StudioI18n (no conflicts with shell/settings catalogs).
  function registerI18nCatalog() {
    const api = globalObj.StudioI18n;
    if (!api || typeof api.register !== "function") return;
    api.register({
      "Thêm nhiều giọng OmniVoice": "Add multiple OmniVoice voices",
      "Mỗi giọng cần 1–8 mẫu Trung tính. Mỗi tệp dài 1–20 giây. Vui, Buồn và Giận là tùy chọn.": "Each voice needs 1–8 Neutral clips. Each clip must be 1–20 seconds long. Happy, Sad and Angry are optional.",
      "Nếu mỗi người có một bản thu, chọn các tệp cùng lúc. Tên tệp sẽ là tên giọng.": "If each speaker has one recording, select all the files together. Each filename becomes a voice name.",
      "Nếu mỗi người có nhiều bản thu, chọn thư mục cha chứa các thư mục mang tên từng người.": "If each speaker has several recordings, select the parent folder containing one named subfolder per speaker.",
      "Kiểm tra tên và các mẫu. Bỏ chọn giọng chưa sẵn sàng rồi bấm Lưu.": "Review the names and clips. Uncheck any voices you want to leave out, then click Save.",
      "Ví dụ cách đặt tên tệp và thư mục": "File and folder naming examples",
      "Mỗi người một tệp": "One recording per speaker",
      "Mỗi người một thư mục": "One folder per speaker",
      "Mai.wav\nNam.mp3": "Mai.wav\nNam.mp3",
      "Mai/neutral.wav\nMai/neutral-2.wav\nMai/happy.wav\nNam/Trung tính.wav": "Mai/neutral.wav\nMai/neutral-2.wav\nMai/happy.wav\nNam/neutral.wav",
      "Chọn nhiều tệp âm thanh": "Choose audio files",
      "Chọn thư mục giọng": "Choose voice folder",
      "Xóa danh sách": "Clear list",
      "Trình duyệt này chưa hỗ trợ chọn thư mục; hãy dùng «Chọn nhiều tệp âm thanh» để thêm từng giọng từ tên tệp.":
        "This browser does not support folder picking; use \"Choose audio files\" to add voices from filenames.",
      "Studio nhận tệp WAV. MP3, M4A, FLAC và OGG cần FFmpeg.": "Studio accepts WAV files. MP3, M4A, FLAC and OGG require FFmpeg.",
      "Danh sách xem trước giọng OmniVoice": "OmniVoice batch review list",
      "Sẵn sàng: {count}": "Ready: {count}",
      "Cần sửa: {count}": "Needs attention: {count}",
      "Đã lưu: {count}": "Saved: {count}",
      "Lỗi: {count}": "Failed: {count}",
      "Chưa rõ: {count}": "Uncertain: {count}",
      "Bỏ qua: {count}": "Excluded: {count}",
      "Sẵn sàng": "Ready",
      "Cần sửa": "Needs attention",
      "Đã loại trừ": "Excluded",
      "Đang chờ…": "Queued…",
      "Đã lưu": "Saved",
      "Lỗi": "Failed",
      "Chưa rõ kết quả": "Uncertain",
      "Xóa": "Remove",
      "Xong": "Done",
      "Lưu hàng loạt": "Save batch",
      "Lưu {count} giọng": {
        one: "Save {count} voice",
        other: "Save {count} voices",
      },
      "Lưu {count} giọng còn lại": {
        one: "Save {count} remaining voice",
        other: "Save {count} remaining voices",
      },
      "Thử lại {count} giọng lỗi": {
        one: "Retry {count} failed voice",
        other: "Retry {count} failed voices",
      },
      "Bao gồm giọng {name}": "Include voice {name}",
      "Tên giọng cho {source}": "Voice name for {source}",
      "Xóa dòng {name}": "Remove row {name}",
      "Nguồn: {source}": "Source: {source}",
      "Trung tính: {count} (chính: {primary})": "Neutral: {count} (primary: {primary})",
      "Trung tính: 0 (thiếu)": "Neutral: 0 (missing)",
      "{emotion}: {count} (trùng)": "{emotion}: {count} (ambiguous)",
      "Không tìm thấy tệp âm thanh nào trong thư mục đã chọn.":
        "No audio files were found in the selected folder.",
      "Tên giọng không được để trống.": "Voice name cannot be empty.",
      "Tên giọng phải có từ 1 đến 80 ký tự.": "Voice name must be between 1 and 80 characters.",
      "Tên giọng không được chứa ký tự điều khiển hoặc xuống dòng.":
        "Voice name cannot contain control characters or line breaks.",
      "Tên giọng không được bắt đầu hoặc kết thúc bằng dấu chấm.":
        "Voice name cannot start or end with a period.",
      'Tên giọng không được chứa ký tự đường dẫn hoặc ký tự cấm (<>:"/\\|?*).':
        'Voice name cannot contain path separators or forbidden characters (<>:"/\\|?*).',
      "Tên giọng «{name}» trùng với tên hệ thống dành riêng của Windows.":
        'Voice name "{name}" matches a reserved Windows system name.',
      "Trùng tên với dòng khác trong danh sách ({name}). Hãy đổi tên hoặc bỏ qua/xóa một dòng.":
        'Duplicate name in this batch ({name}). Rename, exclude, or remove one row.',
      "Tên «{name}» đã tồn tại trong thư viện OmniVoice. Hãy đổi tên khác để không ghi đè.":
        '"{name}" already exists in the OmniVoice library. Choose a different name to avoid overwriting.',
      "Thiếu tệp Trung tính bắt buộc (neutral.wav hoặc Trung tính.wav).":
        "Missing required Neutral clip (neutral.wav or Trung tinh.wav).",
      "Thiếu tệp Trung tính bắt buộc. Tệp chưa khớp nhãn: {files}":
        "Missing required Neutral clip. Unmatched files: {files}",
      "Vượt quá giới hạn {max} tệp Trung tính (đang có {count} tệp).":
        "Exceeds the limit of {max} Neutral clips (found {count}).",
      "Trùng nhiều tệp cho cảm xúc {emotion}: {files}. Chỉ giữ 1 tệp cho mỗi cảm xúc tùy chọn.":
        "Multiple files matched {emotion}: {files}. Keep only 1 clip per optional emotion.",
      "Định dạng không hỗ trợ: {files} (chỉ hỗ trợ WAV, MP3, M4A, FLAC, OGG).":
        "Unsupported format: {files} (supports WAV, MP3, M4A, FLAC, OGG).",
      "Tệp âm thanh bị rỗng: {file}.": "Audio file is empty: {file}.",
      "Tệp «{file}» vượt quá giới hạn {limit} MB.": 'File "{file}" exceeds the {limit} MB limit.',
      "Tổng dung lượng tệp của giọng này vượt quá giới hạn {limit} MB.":
        "Total file size for this voice exceeds the {limit} MB limit.",
      "Tệp cảm xúc «{files}» nằm trực tiếp ngoài thư mục cha thay vì trong thư mục con của từng giọng.":
        'Emotion file "{files}" is directly in the parent folder instead of inside a speaker subfolder.',
      "Tệp âm thanh không khớp nhãn cảm xúc (sẽ bỏ qua): {files}":
        "Unrecognized audio files (will be skipped): {files}",
      "Tệp âm thanh trong thư mục con lồng sâu (sẽ bỏ qua): {files}":
        "Audio files in nested subfolders (will be skipped): {files}",
      "Tệp khác trong thư mục (sẽ bỏ qua): {files}":
        "Other non-audio files in folder (will be skipped): {files}",
      "Kết quả gửi chưa rõ (mất kết nối). Giọng có thể đã được tạo — hãy kiểm tra hoặc thử lại; nếu máy chủ báo trùng tên, giọng đã tồn tại và sẽ không bị ghi đè.":
        "Request outcome is uncertain (connection interrupted). The voice may already exist — check or retry; if the server reports a duplicate, it will not be overwritten.",
      "Đã tạo thành công trong thư viện OmniVoice.": "Created in the OmniVoice library.",
      "Tiến độ tạo nhiều giọng OmniVoice": "Batch OmniVoice voice creation progress",
      "Đang lưu {current}/{total}: {name}…": "Saving {current}/{total}: {name}…",
      "Đã thêm xong {count} giọng vào thư viện OmniVoice.": {
        one: "Added {count} voice to the OmniVoice library.",
        other: "Added {count} voices to the OmniVoice library.",
      },
      "Đã thêm {saved} giọng; còn {failed} giọng gặp lỗi. Bạn có thể sửa tên hoặc bấm Thử lại để chỉ gửi các dòng lỗi.":
        "Saved {saved}, failed {failed}. Edit names or click Retry to resend only failed rows.",
      "Không thể tạo {count} giọng đã chọn. Kiểm tra lỗi ở từng dòng rồi thử lại.": {
        one: "Could not create {count} selected voice. Check row errors and retry.",
        other: "Could not create {count} selected voices. Check row errors and retry.",
      },
      "Có {count} dòng chưa hợp lệ sẽ không được lưu cho tới khi bạn sửa hoặc bỏ qua.": {
        one: "{count} invalid row will not be saved until fixed or excluded.",
        other: "{count} invalid rows will not be saved until fixed or excluded.",
      },
      "Không có dòng hợp lệ nào để lưu. Hãy sửa lỗi ở danh sách xem trước trước khi lưu.":
        "No eligible rows to save. Fix issues in the review list before saving.",
    });
  }

  function t(source, params) {
    const api = globalObj.StudioI18n;
    if (api && typeof api.t === "function") {
      return api.t(source, params || {});
    }
    if (!params) return String(source || "");
    return String(source || "").replace(/\{([a-zA-Z0-9_]+)\}/g, (match, key) => (
      Object.prototype.hasOwnProperty.call(params, key) && params[key] !== undefined && params[key] !== null
        ? String(params[key])
        : match
    ));
  }

  function naturalCompare(a, b) {
    const sa = String(a || "");
    const sb = String(b || "");
    const cmp = sa.localeCompare(sb, undefined, { numeric: true, sensitivity: "base" });
    if (cmp !== 0) return cmp;
    return sa < sb ? -1 : (sa > sb ? 1 : 0);
  }

  function getBaseName(rawName) {
    const cleaned = String(rawName || "").replace(/\\/g, "/");
    const idx = cleaned.lastIndexOf("/");
    return idx >= 0 ? cleaned.slice(idx + 1) : cleaned;
  }

  function splitFileName(baseName) {
    const clean = String(baseName || "");
    const dot = clean.lastIndexOf(".");
    if (dot <= 0) return { stem: clean, ext: "" };
    return {
      stem: clean.slice(0, dot),
      ext: clean.slice(dot + 1).toLowerCase(),
    };
  }

  function isSupportedAudioName(baseName) {
    return SUPPORTED_EXT_RE.test(String(baseName || "").trim());
  }

  function isIgnoredSystemFile(baseName) {
    const clean = String(baseName || "").trim();
    if (!clean) return true;
    if (clean.startsWith(".")) return true;
    return IGNORED_SYSTEM_FILES.has(clean.toLowerCase());
  }

  function normalizeVoiceName(rawName) {
    const raw = String(rawName || "");
    const nfc = typeof raw.normalize === "function" ? raw.normalize("NFC") : raw;
    return nfc.trim();
  }

  function voiceNameKey(rawName) {
    return normalizeVoiceName(rawName).toLocaleLowerCase();
  }

  function foldForEmotionMatch(rawStem) {
    const raw = String(rawStem || "");
    const nfd = typeof raw.normalize === "function" ? raw.normalize("NFD") : raw;
    return nfd
      .replace(/[\u0300-\u036f]/g, "")
      .replace(/đ/g, "d")
      .replace(/Đ/g, "d")
      .toLowerCase()
      .replace(/[\s_-]+/g, " ")
      .trim();
  }

  function classifyEmotionFilename(baseName) {
    const { stem, ext } = splitFileName(baseName);
    if (!isSupportedAudioName(baseName)) return null;
    const compact = foldForEmotionMatch(stem);
    if (!compact) return null;

    if (
      compact === "neutral" ||
      compact === "trung tinh" ||
      compact === "trungtinh" ||
      compact === "binh thuong" ||
      compact === "binhthuong"
    ) {
      return {
        emotion: "neutral",
        isUnnumbered: true,
        numIndex: 0,
        isCanonicalEn: compact === "neutral",
        ext,
      };
    }

    const neutralNumMatch = /^(neutral|trung\s*tinh|binh\s*thuong)(?:[\s_-]*0*([1-9][0-9]*))$/.exec(compact);
    if (neutralNumMatch) {
      return {
        emotion: "neutral",
        isUnnumbered: false,
        numIndex: Number(neutralNumMatch[2]),
        isCanonicalEn: neutralNumMatch[1] === "neutral",
        ext,
      };
    }

    if (compact === "happy" || compact === "vui" || compact === "vui ve" || compact === "vuive") {
      return { emotion: "happy", isUnnumbered: true, numIndex: 0, isCanonicalEn: compact === "happy", ext };
    }
    if (compact === "sad" || compact === "buon" || compact === "buon ba" || compact === "buonba") {
      return { emotion: "sad", isUnnumbered: true, numIndex: 0, isCanonicalEn: compact === "sad", ext };
    }
    if (compact === "angry" || compact === "gian" || compact === "tuc gian" || compact === "tucgian") {
      return { emotion: "angry", isUnnumbered: true, numIndex: 0, isCanonicalEn: compact === "angry", ext };
    }

    return null;
  }

  function sortNeutralEntries(entries) {
    return entries.slice().sort((a, b) => {
      const aUn = a.isUnnumbered ? 0 : 1;
      const bUn = b.isUnnumbered ? 0 : 1;
      if (aUn !== bUn) return aUn - bUn;

      const aIdx = Number.isFinite(a.numIndex) ? a.numIndex : 0;
      const bIdx = Number.isFinite(b.numIndex) ? b.numIndex : 0;
      if (aIdx !== bIdx) return aIdx - bIdx;

      const aEn = a.isCanonicalEn ? 0 : 1;
      const bEn = b.isCanonicalEn ? 0 : 1;
      if (aEn !== bEn) return aEn - bEn;

      const aWav = a.ext === "wav" ? 0 : 1;
      const bWav = b.ext === "wav" ? 0 : 1;
      if (aWav !== bWav) return aWav - bWav;

      return naturalCompare(a.baseName, b.baseName);
    });
  }

  function validateVoiceName(rawName) {
    const cleaned = normalizeVoiceName(rawName);
    if (!cleaned) return { ok: false, kind: "empty_name", cleaned };
    if (cleaned.length > MAX_VOICE_NAME_CHARS) return { ok: false, kind: "name_too_long", cleaned };
    if (UNICODE_CTRL_RE.test(cleaned)) return { ok: false, kind: "name_control_chars", cleaned };
    if (cleaned.startsWith(".") || cleaned.endsWith(".")) return { ok: false, kind: "name_dots", cleaned };
    if (WINDOWS_FORBIDDEN_RE.test(cleaned)) return { ok: false, kind: "name_forbidden_chars", cleaned };
    const stem = cleaned.split(".")[0].replace(/ +$/, "").toUpperCase();
    if (WINDOWS_RESERVED_NAMES.has(stem)) {
      return { ok: false, kind: "name_windows_reserved", cleaned };
    }
    return { ok: true, kind: "", cleaned };
  }

  function getEmotionLabel(key) {
    if (key === "neutral") return t("Trung tính");
    if (key === "happy") return t("Vui");
    if (key === "sad") return t("Buồn");
    if (key === "angry") return t("Giận");
    return key;
  }

  let nextRowSeq = 1;

  function createRow({
    sourceMode,
    sourceLabel,
    name,
    neutral = [],
    optional = null,
    unknownAudio = [],
    nestedAudio = [],
    unsupportedFiles = [],
    misplacedRootEmotion = false,
  }) {
    return {
      id: `omni-batch-row-${nextRowSeq++}`,
      sourceMode,
      sourceLabel,
      name: normalizeVoiceName(name),
      included: true,
      neutral: sortNeutralEntries(neutral),
      optional: {
        happy: optional && Array.isArray(optional.happy) ? optional.happy.slice().sort((a, b) => naturalCompare(a.baseName, b.baseName)) : [],
        sad: optional && Array.isArray(optional.sad) ? optional.sad.slice().sort((a, b) => naturalCompare(a.baseName, b.baseName)) : [],
        angry: optional && Array.isArray(optional.angry) ? optional.angry.slice().sort((a, b) => naturalCompare(a.baseName, b.baseName)) : [],
      },
      unknownAudio: unknownAudio.slice().sort(naturalCompare),
      nestedAudio: nestedAudio.slice().sort(naturalCompare),
      unsupportedFiles: unsupportedFiles.slice().sort(naturalCompare),
      misplacedRootEmotion: Boolean(misplacedRootEmotion),
      saveState: "pending",
      savedVoice: null,
      serverError: "",
      serverErrorCode: "",
      issues: [],
      warnings: [],
      eligible: false,
    };
  }

  function parseFlatFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    files.sort((a, b) => naturalCompare(getBaseName(a.name), getBaseName(b.name)));
    const rows = [];
    for (const file of files) {
      const baseName = getBaseName(file.name);
      const { stem, ext } = splitFileName(baseName);
      if (isSupportedAudioName(baseName)) {
        rows.push(createRow({
          sourceMode: "flat",
          sourceLabel: baseName,
          name: stem,
          neutral: [{
            file,
            baseName,
            ext,
            isUnnumbered: true,
            numIndex: 0,
            isCanonicalEn: true,
          }],
        }));
      } else {
        rows.push(createRow({
          sourceMode: "flat",
          sourceLabel: baseName,
          name: stem || baseName,
          neutral: [],
          unsupportedFiles: [baseName],
        }));
      }
    }
    return rows;
  }

  function createFolderBucket(folderName) {
    return {
      folderName,
      neutral: [],
      optional: { happy: [], sad: [], angry: [] },
      unknownAudio: [],
      nestedAudio: [],
      unsupportedFiles: [],
    };
  }

  function classifyFileIntoBucket(bucket, file, baseName) {
    if (isSupportedAudioName(baseName)) {
      const match = classifyEmotionFilename(baseName);
      if (!match) {
        bucket.unknownAudio.push(baseName);
        return;
      }
      const entry = {
        file,
        baseName,
        ext: match.ext,
        isUnnumbered: match.isUnnumbered,
        numIndex: match.numIndex,
        isCanonicalEn: match.isCanonicalEn,
      };
      if (match.emotion === "neutral") {
        bucket.neutral.push(entry);
      } else {
        bucket.optional[match.emotion].push(entry);
      }
    } else {
      bucket.unsupportedFiles.push(baseName);
    }
  }

  function parseDirectoryFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    const bucketsByKey = new Map();
    const rootFiles = [];
    let commonRootName = "";

    function ensureBucket(folderName) {
      if (!bucketsByKey.has(folderName)) {
        bucketsByKey.set(folderName, createFolderBucket(folderName));
      }
      return bucketsByKey.get(folderName);
    }

    for (const file of files) {
      const rel = String(file.webkitRelativePath || file.name || "").replace(/\\/g, "/").replace(/^\/+/, "");
      const parts = rel.split("/").filter(Boolean);
      if (parts.length === 0) continue;
      const baseName = parts[parts.length - 1];
      if (isIgnoredSystemFile(baseName)) continue;

      if (parts.length >= 3) {
        if (!commonRootName) commonRootName = parts[0];
        const speakerFolder = parts[1];
        if (speakerFolder.startsWith(".")) continue;
        const bucket = ensureBucket(speakerFolder);
        if (parts.length === 3) {
          classifyFileIntoBucket(bucket, file, baseName);
        } else if (isSupportedAudioName(baseName)) {
          bucket.nestedAudio.push(parts.slice(2).join("/"));
        }
      } else if (parts.length === 2) {
        if (!commonRootName) commonRootName = parts[0];
        rootFiles.push({ file, baseName });
      } else {
        rootFiles.push({ file, baseName });
      }
    }

    const rows = [];

    if (bucketsByKey.size === 0 && rootFiles.length > 0) {
      // User picked either a single grouped speaker folder directly or a flat folder of audio files.
      const anyEmotionRoot = rootFiles.some(
        (item) => isSupportedAudioName(item.baseName) && Boolean(classifyEmotionFilename(item.baseName)),
      );
      if (anyEmotionRoot && commonRootName) {
        const bucket = createFolderBucket(normalizeVoiceName(commonRootName));
        for (const item of rootFiles) {
          classifyFileIntoBucket(bucket, item.file, item.baseName);
        }
        rows.push(createRow({
          sourceMode: "folder",
          sourceLabel: `${bucket.folderName}/`,
          name: bucket.folderName,
          neutral: bucket.neutral,
          optional: bucket.optional,
          unknownAudio: bucket.unknownAudio,
          nestedAudio: bucket.nestedAudio,
          unsupportedFiles: bucket.unsupportedFiles,
        }));
      } else {
        const flatRows = parseFlatFiles(rootFiles.map((item) => item.file));
        for (const r of flatRows) rows.push(r);
      }
      return rows;
    }

    const sortedBuckets = Array.from(bucketsByKey.values()).sort((a, b) => naturalCompare(a.folderName, b.folderName));
    for (const bucket of sortedBuckets) {
      rows.push(createRow({
        sourceMode: "folder",
        sourceLabel: `${bucket.folderName}/`,
        name: bucket.folderName,
        neutral: bucket.neutral,
        optional: bucket.optional,
        unknownAudio: bucket.unknownAudio,
        nestedAudio: bucket.nestedAudio,
        unsupportedFiles: bucket.unsupportedFiles,
      }));
    }

    // Handle any audio files left directly inside the parent root alongside subfolders.
    const sortedRoots = rootFiles
      .filter((item) => isSupportedAudioName(item.baseName))
      .sort((a, b) => naturalCompare(a.baseName, b.baseName));
    for (const item of sortedRoots) {
      const { stem, ext } = splitFileName(item.baseName);
      if (classifyEmotionFilename(item.baseName)) {
        rows.push(createRow({
          sourceMode: "folder",
          sourceLabel: item.baseName,
          name: stem,
          neutral: [],
          unknownAudio: [item.baseName],
          misplacedRootEmotion: true,
        }));
      } else {
        rows.push(createRow({
          sourceMode: "flat",
          sourceLabel: item.baseName,
          name: stem,
          neutral: [{
            file: item.file,
            baseName: item.baseName,
            ext,
            isUnnumbered: true,
            numIndex: 0,
            isCanonicalEn: true,
          }],
        }));
      }
    }

    return rows;
  }

  function supportsDirectoryPicker(inputEl) {
    if (!inputEl) return false;
    return "webkitdirectory" in inputEl || "directory" in inputEl;
  }

  function formatIssueMessage(issue) {
    const p = issue.params || {};
    switch (issue.kind) {
      case "empty_name":
        return t("Tên giọng không được để trống.");
      case "name_too_long":
        return t("Tên giọng phải có từ 1 đến 80 ký tự.");
      case "name_control_chars":
        return t("Tên giọng không được chứa ký tự điều khiển hoặc xuống dòng.");
      case "name_dots":
        return t("Tên giọng không được bắt đầu hoặc kết thúc bằng dấu chấm.");
      case "name_forbidden_chars":
        return t('Tên giọng không được chứa ký tự đường dẫn hoặc ký tự cấm (<>:"/\\|?*).');
      case "name_windows_reserved":
        return t("Tên giọng «{name}» trùng với tên hệ thống dành riêng của Windows.", { name: p.name || "" });
      case "duplicate_in_batch":
        return t("Trùng tên với dòng khác trong danh sách ({name}). Hãy đổi tên hoặc bỏ qua/xóa một dòng.", { name: p.name || "" });
      case "duplicate_existing":
        return t("Tên «{name}» đã tồn tại trong thư viện OmniVoice. Hãy đổi tên khác để không ghi đè.", { name: p.name || "" });
      case "missing_neutral":
        if (p.unmatched) {
          return t("Thiếu tệp Trung tính bắt buộc. Tệp chưa khớp nhãn: {files}", { files: p.unmatched });
        }
        return t("Thiếu tệp Trung tính bắt buộc (neutral.wav hoặc Trung tính.wav).");
      case "too_many_neutral":
        return t("Vượt quá giới hạn {max} tệp Trung tính (đang có {count} tệp).", {
          max: p.max || MAX_NEUTRAL_SAMPLES,
          count: p.count || 0,
        });
      case "ambiguous_emotion":
        return t("Trùng nhiều tệp cho cảm xúc {emotion}: {files}. Chỉ giữ 1 tệp cho mỗi cảm xúc tùy chọn.", {
          emotion: getEmotionLabel(p.emotion || ""),
          files: p.files || "",
        });
      case "unsupported_format":
        return t("Định dạng không hỗ trợ: {files} (chỉ hỗ trợ WAV, MP3, M4A, FLAC, OGG).", { files: p.files || "" });
      case "empty_audio":
        return t("Tệp âm thanh bị rỗng: {file}.", { file: p.file || "" });
      case "file_too_large":
        return t("Tệp «{file}» vượt quá giới hạn {limit} MB.", { file: p.file || "", limit: p.limit || 16 });
      case "payload_too_large":
        return t("Tổng dung lượng tệp của giọng này vượt quá giới hạn {limit} MB.", { limit: p.limit || 65 });
      case "misplaced_root_emotion":
        return t("Tệp cảm xúc «{files}» nằm trực tiếp ngoài thư mục cha thay vì trong thư mục con của từng giọng.", {
          files: p.files || "",
        });
      default:
        return "";
    }
  }

  function formatWarningMessage(warning) {
    const p = warning.params || {};
    switch (warning.kind) {
      case "unknown_audio_ignored":
        return t("Tệp âm thanh không khớp nhãn cảm xúc (sẽ bỏ qua): {files}", { files: p.files || "" });
      case "nested_audio_ignored":
        return t("Tệp âm thanh trong thư mục con lồng sâu (sẽ bỏ qua): {files}", { files: p.files || "" });
      case "unsupported_files_ignored":
        return t("Tệp khác trong thư mục (sẽ bỏ qua): {files}", { files: p.files || "" });
      default:
        return "";
    }
  }

  // Controller state
  let host = null;
  let initialized = false;
  const dom = {};
  const state = {
    rows: [],
    busy: false,
    originCtx: { origin: "settings" },
    progress: { current: 0, total: 0, activeName: "" },
    banner: null, // { tone: "info"|"success"|"warning"|"error", kind: string, params?: object }
    dirSupported: true,
    focusedVoiceSelectOnClose: false,
  };

  function getExistingVoiceNameKeys() {
    const keys = new Set();
    if (host && typeof host.getCatalogVoices === "function") {
      const voices = host.getCatalogVoices("omnivoice");
      if (Array.isArray(voices)) {
        for (const v of voices) {
          if (v && v.label) keys.add(voiceNameKey(v.label));
        }
      }
    }
    for (const row of state.rows) {
      if (row.saveState === "saved") {
        const label = (row.savedVoice && row.savedVoice.label) || row.name;
        if (label) keys.add(voiceNameKey(label));
      }
    }
    return keys;
  }

  function revalidateAllRows() {
    const existingKeys = getExistingVoiceNameKeys();
    const batchNameCounts = new Map();

    for (const row of state.rows) {
      if (row.saveState === "saved" || !row.included) continue;
      const key = voiceNameKey(row.name);
      if (key) {
        batchNameCounts.set(key, (batchNameCounts.get(key) || 0) + 1);
      }
    }

    for (const row of state.rows) {
      if (row.saveState === "saved") {
        row.issues = [];
        row.warnings = [];
        row.eligible = false;
        continue;
      }

      const issues = [];
      const warnings = [];

      if (row.misplacedRootEmotion) {
        issues.push({
          kind: "misplaced_root_emotion",
          params: { files: row.unknownAudio.join(", ") || row.sourceLabel },
        });
      }

      const nameCheck = validateVoiceName(row.name);
      if (!nameCheck.ok) {
        issues.push({ kind: nameCheck.kind, params: { name: nameCheck.cleaned } });
      } else {
        const key = voiceNameKey(nameCheck.cleaned);
        if (existingKeys.has(key)) {
          issues.push({ kind: "duplicate_existing", params: { name: nameCheck.cleaned } });
        }
        if (row.included && (batchNameCounts.get(key) || 0) > 1) {
          issues.push({ kind: "duplicate_in_batch", params: { name: nameCheck.cleaned } });
        }
      }

      if (row.sourceMode === "flat" && row.unsupportedFiles.length > 0) {
        issues.push({
          kind: "unsupported_format",
          params: { files: row.unsupportedFiles.join(", ") },
        });
      } else if (!row.misplacedRootEmotion && row.neutral.length === 0) {
        const unmatched = row.unknownAudio.concat(row.unsupportedFiles).concat(row.nestedAudio);
        issues.push({
          kind: "missing_neutral",
          params: unmatched.length > 0 ? { unmatched: unmatched.join(", ") } : {},
        });
      } else if (row.neutral.length > MAX_NEUTRAL_SAMPLES) {
        issues.push({
          kind: "too_many_neutral",
          params: { count: row.neutral.length, max: MAX_NEUTRAL_SAMPLES },
        });
      }

      for (const emo of OPTIONAL_EMOTIONS) {
        const list = row.optional[emo] || [];
        if (list.length > 1) {
          issues.push({
            kind: "ambiguous_emotion",
            params: { emotion: emo, files: list.map((x) => x.baseName).join(", ") },
          });
        }
      }

      // Check file sizes for mapped audio files
      const mappedEntries = row.neutral.slice();
      for (const emo of OPTIONAL_EMOTIONS) {
        if (row.optional[emo] && row.optional[emo].length === 1) {
          mappedEntries.push(row.optional[emo][0]);
        }
      }
      let totalBytes = 0;
      for (const entry of mappedEntries) {
        const sz = entry && entry.file ? Number(entry.file.size) : 0;
        totalBytes += Number.isFinite(sz) ? sz : 0;
        if (sz === 0) {
          issues.push({ kind: "empty_audio", params: { file: entry.baseName } });
        } else if (sz > MAX_AUDIO_PART_BYTES) {
          issues.push({
            kind: "file_too_large",
            params: { file: entry.baseName, limit: Math.round(MAX_AUDIO_PART_BYTES / (1024 * 1024)) },
          });
        }
      }
      if (totalBytes > MAX_MULTIPART_REQUEST_BYTES) {
        issues.push({
          kind: "payload_too_large",
          params: { limit: Math.round(MAX_MULTIPART_REQUEST_BYTES / (1024 * 1024)) },
        });
      }

      if (row.neutral.length >= 1) {
        if (row.unknownAudio.length > 0) {
          warnings.push({ kind: "unknown_audio_ignored", params: { files: row.unknownAudio.join(", ") } });
        }
        if (row.nestedAudio.length > 0) {
          warnings.push({ kind: "nested_audio_ignored", params: { files: row.nestedAudio.join(", ") } });
        }
        if (row.sourceMode === "folder" && row.unsupportedFiles.length > 0) {
          warnings.push({ kind: "unsupported_files_ignored", params: { files: row.unsupportedFiles.join(", ") } });
        }
      }

      row.issues = issues;
      row.warnings = warnings;
      row.eligible = Boolean(row.included && row.saveState !== "saved" && issues.length === 0);
    }
  }

  function computeSummaryCounts() {
    let total = 0;
    let ready = 0;
    let invalid = 0;
    let excluded = 0;
    let saved = 0;
    let failed = 0;
    let uncertain = 0;
    let retryEligible = 0;
    let eligible = 0;

    for (const row of state.rows) {
      total += 1;
      if (row.saveState === "saved") {
        saved += 1;
        continue;
      }
      if (!row.included) {
        excluded += 1;
        continue;
      }
      if (row.issues.length > 0) {
        invalid += 1;
        continue;
      }
      eligible += 1;
      if (row.saveState === "failed") {
        failed += 1;
        retryEligible += 1;
      } else if (row.saveState === "uncertain") {
        uncertain += 1;
        retryEligible += 1;
      } else {
        ready += 1;
      }
    }
    return { total, ready, invalid, excluded, saved, failed, uncertain, retryEligible, eligible };
  }

  function buildDialogDom() {
    if (dom.dialog) return;
    if (typeof document === "undefined" || !document.body) return;

    const dialog = document.createElement("dialog");
    dialog.id = "omni-batch-voice-dialog";
    dialog.className = "modal-dialog modal-omni-batch";
    dialog.setAttribute("aria-labelledby", "omni-batch-title");
    dialog.setAttribute("aria-describedby", "omni-batch-desc");

    const form = document.createElement("form");
    form.id = "omni-batch-voice-form";
    form.className = "modal-form";
    form.noValidate = true;

    const header = document.createElement("header");
    header.className = "modal-header";
    const title = document.createElement("h2");
    title.id = "omni-batch-title";
    title.className = "modal-title";
    const desc = document.createElement("p");
    desc.id = "omni-batch-desc";
    desc.className = "modal-subtitle";
    header.appendChild(title);
    header.appendChild(desc);

    const body = document.createElement("div");
    body.className = "modal-body";

    // Inline practical steps + naming example
    const guide = document.createElement("section");
    guide.id = "omni-batch-guide";
    guide.className = "omni-batch-guide";
    const stepsList = document.createElement("ol");
    stepsList.className = "omni-batch-guide-steps";
    const step1 = document.createElement("li");
    const step2 = document.createElement("li");
    const step3 = document.createElement("li");
    stepsList.appendChild(step1);
    stepsList.appendChild(step2);
    stepsList.appendChild(step3);
    guide.appendChild(stepsList);

    const exDetails = document.createElement("details");
    exDetails.id = "omni-batch-example-details";
    exDetails.className = "omni-batch-example-details";
    exDetails.open = globalObj.matchMedia("(min-width: 640px)").matches;
    const exSummary = document.createElement("summary");
    exSummary.className = "omni-batch-example-summary";
    const exGrid = document.createElement("div");
    exGrid.className = "omni-batch-example-grid";

    const flatCard = document.createElement("div");
    flatCard.className = "omni-batch-example-card";
    const flatTitle = document.createElement("span");
    flatTitle.className = "omni-batch-example-title";
    const flatCode = document.createElement("pre");
    flatCode.className = "omni-batch-example-code";
    flatCard.appendChild(flatTitle);
    flatCard.appendChild(flatCode);

    const dirCard = document.createElement("div");
    dirCard.className = "omni-batch-example-card";
    const dirTitle = document.createElement("span");
    dirTitle.className = "omni-batch-example-title";
    const dirCode = document.createElement("pre");
    dirCode.className = "omni-batch-example-code";
    dirCard.appendChild(dirTitle);
    dirCard.appendChild(dirCode);

    exGrid.appendChild(flatCard);
    exGrid.appendChild(dirCard);
    exDetails.appendChild(exSummary);
    exDetails.appendChild(exGrid);
    guide.appendChild(exDetails);
    body.appendChild(guide);

    // Hidden native file inputs
    const filesInput = document.createElement("input");
    filesInput.id = "omni-batch-files-input";
    filesInput.type = "file";
    filesInput.multiple = true;
    filesInput.accept = AUDIO_ACCEPT;
    filesInput.hidden = true;

    const dirInput = document.createElement("input");
    dirInput.id = "omni-batch-dir-input";
    dirInput.type = "file";
    dirInput.multiple = true;
    dirInput.setAttribute("webkitdirectory", "");
    dirInput.setAttribute("directory", "");
    dirInput.hidden = true;

    state.dirSupported = supportsDirectoryPicker(dirInput);

    body.appendChild(filesInput);
    body.appendChild(dirInput);

    // Picker toolbar
    const pickerBar = document.createElement("div");
    pickerBar.className = "omni-batch-picker-bar";
    const pickerActions = document.createElement("div");
    pickerActions.className = "omni-batch-picker-actions";

    const pickFilesWrap = document.createElement("sakuga-studio-button");
    pickFilesWrap.setAttribute("variant", "secondary");
    pickFilesWrap.setAttribute("size", "sm");
    pickFilesWrap.setAttribute("sfx", "none");
    const pickFilesBtn = document.createElement("button");
    pickFilesBtn.id = "omni-batch-pick-files-btn";
    pickFilesBtn.type = "button";
    pickFilesWrap.appendChild(pickFilesBtn);

    const pickDirWrap = document.createElement("sakuga-studio-button");
    pickDirWrap.id = "omni-batch-pick-dir-wrap";
    pickDirWrap.setAttribute("variant", "secondary");
    pickDirWrap.setAttribute("size", "sm");
    pickDirWrap.setAttribute("sfx", "none");
    const pickDirBtn = document.createElement("button");
    pickDirBtn.id = "omni-batch-pick-dir-btn";
    pickDirBtn.type = "button";
    pickDirWrap.appendChild(pickDirBtn);

    pickerActions.appendChild(pickFilesWrap);
    pickerActions.appendChild(pickDirWrap);

    const clearWrap = document.createElement("sakuga-studio-button");
    clearWrap.id = "omni-batch-clear-wrap";
    clearWrap.className = "omni-batch-clear-wrap";
    clearWrap.setAttribute("variant", "secondary");
    clearWrap.setAttribute("size", "sm");
    clearWrap.setAttribute("sfx", "none");
    clearWrap.hidden = true;
    const clearBtn = document.createElement("button");
    clearBtn.id = "omni-batch-clear-btn";
    clearBtn.type = "button";
    clearWrap.appendChild(clearBtn);

    pickerBar.appendChild(pickerActions);
    pickerBar.appendChild(clearWrap);
    body.appendChild(pickerBar);

    const dirFallbackNote = document.createElement("p");
    dirFallbackNote.id = "omni-batch-dir-fallback-note";
    dirFallbackNote.className = "omni-batch-dir-fallback-note";
    dirFallbackNote.hidden = state.dirSupported;
    body.appendChild(dirFallbackNote);

    // Summary bar
    const summaryBar = document.createElement("div");
    summaryBar.id = "omni-batch-summary-bar";
    summaryBar.className = "omni-batch-summary-bar";
    summaryBar.hidden = true;
    const summaryCounts = document.createElement("div");
    summaryCounts.id = "omni-batch-summary-counts";
    summaryCounts.className = "omni-batch-summary-counts";
    summaryBar.appendChild(summaryCounts);
    body.appendChild(summaryBar);

    // Empty state + Review list
    const reviewEmpty = document.createElement("div");
    reviewEmpty.id = "omni-batch-review-empty";
    reviewEmpty.className = "omni-batch-review-empty";
    body.appendChild(reviewEmpty);

    const reviewList = document.createElement("ul");
    reviewList.id = "omni-batch-review-list";
    reviewList.className = "omni-batch-review-list";
    reviewList.setAttribute("role", "list");
    reviewList.hidden = true;
    body.appendChild(reviewList);

    // Progress box
    const progressBox = document.createElement("div");
    progressBox.id = "omni-batch-progress";
    progressBox.className = "omni-batch-progress";
    progressBox.setAttribute("role", "status");
    progressBox.setAttribute("aria-live", "polite");
    progressBox.hidden = true;
    const progressBar = document.createElement("progress");
    progressBar.id = "omni-batch-progress-bar";
    progressBar.className = "omni-batch-progress-bar";
    progressBar.max = 1;
    progressBar.value = 0;
    const progressText = document.createElement("span");
    progressText.id = "omni-batch-progress-text";
    progressText.className = "omni-batch-progress-text";
    progressBox.appendChild(progressBar);
    progressBox.appendChild(progressText);
    body.appendChild(progressBox);

    // Banner feedback
    const feedback = document.createElement("div");
    feedback.id = "omni-batch-feedback";
    feedback.className = "inline-feedback omni-batch-feedback";
    feedback.setAttribute("role", "status");
    feedback.setAttribute("aria-live", "polite");
    feedback.hidden = true;
    body.appendChild(feedback);

    // Footer
    const footer = document.createElement("footer");
    footer.className = "modal-footer";
    const footerMeta = document.createElement("span");
    footerMeta.id = "omni-batch-footer-meta";
    footerMeta.className = "omni-batch-footer-meta";

    const footerActions = document.createElement("div");
    footerActions.className = "omni-batch-footer-actions";

    const cancelWrap = document.createElement("sakuga-studio-button");
    cancelWrap.setAttribute("variant", "secondary");
    cancelWrap.setAttribute("sfx", "none");
    const cancelBtn = document.createElement("button");
    cancelBtn.id = "omni-batch-cancel-btn";
    cancelBtn.type = "button";
    cancelWrap.appendChild(cancelBtn);

    const submitWrap = document.createElement("sakuga-studio-button");
    submitWrap.setAttribute("variant", "primary");
    submitWrap.setAttribute("sfx", "none");
    const submitBtn = document.createElement("button");
    submitBtn.id = "omni-batch-submit-btn";
    submitBtn.type = "submit";
    submitWrap.appendChild(submitBtn);

    footerActions.appendChild(cancelWrap);
    footerActions.appendChild(submitWrap);
    footer.appendChild(footerMeta);
    footer.appendChild(footerActions);

    form.appendChild(header);
    form.appendChild(body);
    form.appendChild(footer);
    dialog.appendChild(form);
    document.body.appendChild(dialog);

    Object.assign(dom, {
      dialog,
      form,
      title,
      desc,
      step1,
      step2,
      step3,
      exSummary,
      flatTitle,
      flatCode,
      dirTitle,
      dirCode,
      filesInput,
      dirInput,
      pickFilesBtn,
      pickDirWrap,
      pickDirBtn,
      dirFallbackNote,
      clearWrap,
      clearBtn,
      summaryBar,
      summaryCounts,
      reviewEmpty,
      reviewList,
      progressBox,
      progressBar,
      progressText,
      feedback,
      footerMeta,
      cancelBtn,
      submitBtn,
    });

    wireDialogEvents();
  }

  function setBtnDisabled(btn, disabled) {
    if (!btn) return;
    if (host && typeof host.setButtonDisabled === "function") {
      host.setButtonDisabled(btn, disabled);
    } else {
      btn.disabled = Boolean(disabled);
    }
  }

  function updateStaticChromeText() {
    if (!dom.dialog) return;
    dom.title.textContent = t("Thêm nhiều giọng OmniVoice");
    dom.desc.textContent = t(
      "Mỗi giọng cần 1–8 mẫu Trung tính. Mỗi tệp dài 1–20 giây. Vui, Buồn và Giận là tùy chọn.",
    );
    dom.step1.textContent = t(
      "Nếu mỗi người có một bản thu, chọn các tệp cùng lúc. Tên tệp sẽ là tên giọng.",
    );
    dom.step2.textContent = t(
      "Nếu mỗi người có nhiều bản thu, chọn thư mục cha chứa các thư mục mang tên từng người.",
    );
    dom.step3.textContent = t(
      "Kiểm tra tên và các mẫu. Bỏ chọn giọng chưa sẵn sàng rồi bấm Lưu.",
    );
    dom.exSummary.textContent = t("Ví dụ cách đặt tên tệp và thư mục");
    dom.flatTitle.textContent = t("Mỗi người một tệp");
    dom.flatCode.textContent = t("Mai.wav\nNam.mp3");
    dom.dirTitle.textContent = t("Mỗi người một thư mục");
    dom.dirCode.textContent = t(
      "Mai/neutral.wav\nMai/neutral-2.wav\nMai/happy.wav\nNam/Trung tính.wav",
    );
    dom.pickFilesBtn.textContent = t("Chọn nhiều tệp âm thanh");
    dom.pickDirBtn.textContent = t("Chọn thư mục giọng");
    dom.clearBtn.textContent = t("Xóa danh sách");
    dom.dirFallbackNote.textContent = t(
      "Trình duyệt này chưa hỗ trợ chọn thư mục; hãy dùng «Chọn nhiều tệp âm thanh» để thêm từng giọng từ tên tệp.",
    );
    dom.reviewEmpty.textContent = t(
      "Studio nhận tệp WAV. MP3, M4A, FLAC và OGG cần FFmpeg.",
    );
    dom.reviewList.setAttribute("aria-label", t("Danh sách xem trước giọng OmniVoice"));
    dom.progressBar.setAttribute("aria-label", t("Tiến độ tạo nhiều giọng OmniVoice"));
  }

  function getRowVisualState(row) {
    if (row.saveState === "saved") return { cls: "is-saved", label: t("Đã lưu") };
    if (row.saveState === "saving") return { cls: "is-saving", label: t("Đang lưu…") };
    if (row.saveState === "queued") return { cls: "is-queued", label: t("Đang chờ…") };
    if (!row.included) return { cls: "is-excluded", label: t("Đã loại trừ") };
    if (row.saveState === "uncertain") return { cls: "is-uncertain", label: t("Chưa rõ kết quả") };
    if (row.saveState === "failed") return { cls: "is-failed", label: t("Lỗi") };
    if (row.issues.length > 0) return { cls: "is-invalid", label: t("Cần sửa") };
    return { cls: "is-ready", label: t("Sẵn sàng") };
  }

  function populateRowMetaAndMessages(li, row) {
    const visual = getRowVisualState(row);
    li.className = `omni-batch-row ${visual.cls}`;
    li.dataset.rowId = row.id;
    li.dataset.saveState = row.saveState;
    li.dataset.eligible = row.eligible ? "true" : "false";

    const locked = state.busy || row.saveState === "saved";

    const checkbox = li.querySelector(".omni-batch-row-checkbox");
    if (checkbox) {
      checkbox.checked = row.included;
      checkbox.disabled = locked;
      checkbox.setAttribute("aria-label", t("Bao gồm giọng {name}", { name: row.name || row.sourceLabel }));
    }

    const nameInput = li.querySelector(".omni-batch-row-name");
    if (nameInput) {
      if (nameInput.value !== row.name) {
        nameInput.value = row.name;
      }
      nameInput.disabled = locked || !row.included;
      nameInput.setAttribute("aria-label", t("Tên giọng cho {source}", { source: row.sourceLabel }));
    }

    const statusBadge = li.querySelector(".omni-batch-status-badge");
    if (statusBadge) {
      statusBadge.className = `omni-batch-status-badge ${visual.cls}`;
      statusBadge.textContent = visual.label;
    }

    const removeBtn = li.querySelector(".omni-batch-remove-btn");
    if (removeBtn) {
      removeBtn.textContent = t("Xóa");
      removeBtn.disabled = locked;
      removeBtn.setAttribute("aria-label", t("Xóa dòng {name}", { name: row.name || row.sourceLabel }));
    }

    const sourceEl = li.querySelector(".omni-batch-row-source");
    if (sourceEl) {
      sourceEl.textContent = t("Nguồn: {source}", { source: row.sourceLabel });
    }

    const emotionsEl = li.querySelector(".omni-batch-row-emotions");
    if (emotionsEl) {
      emotionsEl.textContent = "";
      const neutralChip = document.createElement("span");
      if (row.neutral.length > 0) {
        neutralChip.className = "omni-batch-emo-chip is-primary";
        neutralChip.dataset.emotion = "neutral";
        neutralChip.dataset.count = String(row.neutral.length);
        neutralChip.textContent = t("Trung tính: {count} (chính: {primary})", {
          count: row.neutral.length,
          primary: row.neutral[0].baseName,
        });
      } else {
        neutralChip.className = "omni-batch-emo-chip is-missing";
        neutralChip.dataset.emotion = "neutral";
        neutralChip.dataset.count = "0";
        neutralChip.textContent = t("Trung tính: 0 (thiếu)");
      }
      emotionsEl.appendChild(neutralChip);

      for (const emo of OPTIONAL_EMOTIONS) {
        const list = row.optional[emo] || [];
        if (list.length === 0) continue;
        const chip = document.createElement("span");
        chip.dataset.emotion = emo;
        chip.dataset.count = String(list.length);
        if (list.length > 1) {
          chip.className = "omni-batch-emo-chip is-ambiguous";
          chip.textContent = t("{emotion}: {count} (trùng)", {
            emotion: getEmotionLabel(emo),
            count: list.length,
          });
        } else {
          chip.className = "omni-batch-emo-chip";
          chip.textContent = t("{emotion}: {count} mẫu", {
            emotion: getEmotionLabel(emo),
            count: list.length,
          });
        }
        emotionsEl.appendChild(chip);
      }
    }

    const messagesEl = li.querySelector(".omni-batch-row-messages");
    if (messagesEl) {
      messagesEl.textContent = "";
      const appendMsg = (text, cls) => {
        if (!text) return;
        const p = document.createElement("p");
        p.className = `omni-batch-row-msg ${cls}`;
        p.textContent = text;
        messagesEl.appendChild(p);
      };

      if (row.saveState === "saved") {
        appendMsg(t("Đã tạo thành công trong thư viện OmniVoice."), "is-saved");
      } else if (row.saveState === "uncertain") {
        appendMsg(
          t(
            "Kết quả gửi chưa rõ (mất kết nối). Giọng có thể đã được tạo — hãy kiểm tra hoặc thử lại; nếu máy chủ báo trùng tên, giọng đã tồn tại và sẽ không bị ghi đè.",
          ),
          "is-warning",
        );
      } else if (row.saveState === "failed" && row.serverError) {
        appendMsg(row.serverError, "is-error");
      }

      if (row.saveState !== "saved") {
        for (const issue of row.issues) {
          appendMsg(formatIssueMessage(issue), "is-error");
        }
        for (const warning of row.warnings) {
          appendMsg(formatWarningMessage(warning), "is-warning");
        }
      }
      messagesEl.hidden = messagesEl.childNodes.length === 0;
    }
  }

  function createRowElement(row) {
    const li = document.createElement("li");
    li.className = "omni-batch-row";
    li.dataset.rowId = row.id;

    const top = document.createElement("div");
    top.className = "omni-batch-row-top";

    const incLabel = document.createElement("label");
    incLabel.className = "omni-batch-row-include";
    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "omni-batch-row-checkbox";
    checkbox.addEventListener("change", () => {
      if (state.busy || row.saveState === "saved") return;
      row.included = Boolean(checkbox.checked);
      revalidateAllRows();
      renderReviewRowsInPlace();
      renderSummaryAndFooter();
    });
    incLabel.appendChild(checkbox);

    const nameWrap = document.createElement("div");
    nameWrap.className = "omni-batch-row-name-wrap";
    const nameInput = document.createElement("input");
    nameInput.type = "text";
    nameInput.className = "omni-batch-row-name";
    nameInput.maxLength = MAX_VOICE_NAME_CHARS;
    nameInput.autocomplete = "off";
    nameInput.addEventListener("input", () => {
      if (state.busy || row.saveState === "saved") return;
      row.name = nameInput.value;
      if (row.saveState === "failed" || row.saveState === "uncertain") {
        row.serverError = "";
        row.serverErrorCode = "";
        row.saveState = "pending";
      }
      revalidateAllRows();
      renderReviewRowsInPlace();
      renderSummaryAndFooter();
    });
    nameWrap.appendChild(nameInput);

    const right = document.createElement("div");
    right.className = "omni-batch-row-right";
    const statusBadge = document.createElement("span");
    statusBadge.className = "omni-batch-status-badge";
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "omni-batch-remove-btn";
    removeBtn.addEventListener("click", () => {
      if (state.busy || row.saveState === "saved") return;
      const idx = state.rows.indexOf(row);
      if (idx >= 0) {
        state.rows.splice(idx, 1);
      }
      if (state.rows.length === 0) {
        state.banner = null;
      }
      revalidateAllRows();
      renderAll();
      if (state.rows.length === 0 && host && typeof host.safeFocus === "function") {
        host.safeFocus(dom.pickFilesBtn);
      }
    });
    right.appendChild(statusBadge);
    right.appendChild(removeBtn);

    top.appendChild(incLabel);
    top.appendChild(nameWrap);
    top.appendChild(right);

    const meta = document.createElement("div");
    meta.className = "omni-batch-row-meta";
    const sourceEl = document.createElement("span");
    sourceEl.className = "omni-batch-row-source";
    const emotionsEl = document.createElement("div");
    emotionsEl.className = "omni-batch-row-emotions";
    meta.appendChild(sourceEl);
    meta.appendChild(emotionsEl);

    const messagesEl = document.createElement("div");
    messagesEl.className = "omni-batch-row-messages";

    li.appendChild(top);
    li.appendChild(meta);
    li.appendChild(messagesEl);

    populateRowMetaAndMessages(li, row);
    return li;
  }

  function renderReviewRowsInPlace() {
    if (!dom.reviewList) return;
    const hasRows = state.rows.length > 0;
    dom.reviewEmpty.hidden = hasRows;
    dom.reviewList.hidden = !hasRows;

    const existingById = new Map();
    for (const child of Array.from(dom.reviewList.children)) {
      if (child.dataset && child.dataset.rowId) {
        existingById.set(child.dataset.rowId, child);
      }
    }

    const desiredIds = new Set(state.rows.map((r) => r.id));
    for (const [id, el] of existingById.entries()) {
      if (!desiredIds.has(id)) {
        el.remove();
        existingById.delete(id);
      }
    }

    for (let i = 0; i < state.rows.length; i += 1) {
      const row = state.rows[i];
      let li = existingById.get(row.id);
      if (!li) {
        li = createRowElement(row);
        dom.reviewList.appendChild(li);
      } else {
        populateRowMetaAndMessages(li, row);
      }
      const currentAtIndex = dom.reviewList.children[i];
      if (currentAtIndex !== li) {
        dom.reviewList.insertBefore(li, currentAtIndex || null);
      }
    }
  }

  function renderBanner() {
    if (!dom.feedback) return;
    const banner = state.banner;
    if (!banner) {
      dom.feedback.hidden = true;
      dom.feedback.textContent = "";
      return;
    }
    let text = "";
    const p = banner.params || {};
    if (banner.kind === "empty_folder") {
      text = t("Không tìm thấy tệp âm thanh nào trong thư mục đã chọn.");
    } else if (banner.kind === "no_eligible") {
      text = t("Không có dòng hợp lệ nào để lưu. Hãy sửa lỗi ở danh sách xem trước trước khi lưu.");
    } else if (banner.kind === "all_saved") {
      text = t("Đã thêm xong {count} giọng vào thư viện OmniVoice.", { count: p.saved || 0 });
    } else if (banner.kind === "partial_saved") {
      text = t(
        "Đã thêm {saved} giọng; còn {failed} giọng gặp lỗi. Bạn có thể sửa tên hoặc bấm Thử lại để chỉ gửi các dòng lỗi.",
        { saved: p.saved || 0, failed: p.failed || 0 },
      );
    } else if (banner.kind === "all_failed") {
      text = t("Không thể tạo {count} giọng đã chọn. Kiểm tra lỗi ở từng dòng rồi thử lại.", {
        count: p.failed || 0,
      });
    } else if (banner.rawText) {
      text = banner.rawText;
    }

    const tone = banner.tone || "info";
    dom.feedback.className = `inline-feedback omni-batch-feedback tone-${tone}`;
    dom.feedback.setAttribute("role", tone === "error" ? "alert" : "status");
    dom.feedback.textContent = text;
    dom.feedback.hidden = !text;
  }

  function renderProgress() {
    if (!dom.progressBox) return;
    if (!state.busy) {
      dom.progressBox.hidden = true;
      dom.progressText.textContent = "";
      return;
    }
    dom.progressBox.hidden = false;
    const total = Math.max(1, state.progress.total || 1);
    const current = Math.min(total, Math.max(0, state.progress.current || 0));
    dom.progressBar.max = total;
    dom.progressBar.value = current;
    dom.progressText.textContent = t("Đang lưu {current}/{total}: {name}…", {
      current: Math.min(total, current + 1),
      total,
      name: state.progress.activeName || "",
    });
  }

  function isAllSavedComplete(counts) {
    return (
      counts.total > 0 &&
      counts.saved > 0 &&
      counts.eligible === 0 &&
      counts.invalid === 0 &&
      counts.failed === 0 &&
      counts.uncertain === 0
    );
  }

  function renderSummaryAndFooter() {
    if (!dom.dialog) return;
    const counts = computeSummaryCounts();

    dom.form.setAttribute("aria-busy", state.busy ? "true" : "false");
    setBtnDisabled(dom.pickFilesBtn, state.busy);
    dom.pickDirWrap.hidden = !state.dirSupported;
    dom.dirFallbackNote.hidden = state.dirSupported;
    setBtnDisabled(dom.pickDirBtn, state.busy || !state.dirSupported);
    dom.clearWrap.hidden = counts.total === 0;
    setBtnDisabled(dom.clearBtn, state.busy);

    // Summary pills
    dom.summaryBar.hidden = counts.total === 0;
    if (counts.total > 0) {
      dom.summaryCounts.textContent = "";
      const addPill = (text, cls) => {
        const pill = document.createElement("span");
        pill.className = `omni-batch-stat-pill ${cls}`;
        pill.textContent = text;
        dom.summaryCounts.appendChild(pill);
      };
      if (counts.ready > 0) addPill(t("Sẵn sàng: {count}", { count: counts.ready }), "is-ready");
      if (counts.saved > 0) addPill(t("Đã lưu: {count}", { count: counts.saved }), "is-saved");
      if (counts.invalid > 0) addPill(t("Cần sửa: {count}", { count: counts.invalid }), "is-error");
      if (counts.failed > 0) addPill(t("Lỗi: {count}", { count: counts.failed }), "is-error");
      if (counts.uncertain > 0) addPill(t("Chưa rõ: {count}", { count: counts.uncertain }), "is-error");
      if (counts.excluded > 0) addPill(t("Bỏ qua: {count}", { count: counts.excluded }), "is-excluded");
    }

    // Footer meta
    if (counts.invalid > 0 && counts.eligible > 0) {
      dom.footerMeta.textContent = t(
        "Có {count} dòng chưa hợp lệ sẽ không được lưu cho tới khi bạn sửa hoặc bỏ qua.",
        { count: counts.invalid },
      );
    } else {
      dom.footerMeta.textContent = "";
    }

    // Cancel / Close button
    dom.cancelBtn.textContent = counts.saved > 0 ? t("Đóng") : t("Hủy");
    setBtnDisabled(dom.cancelBtn, state.busy);

    // Primary Submit / Retry / Done button
    const allDone = isAllSavedComplete(counts);
    if (state.busy) {
      dom.submitBtn.textContent = t("Đang lưu…");
      setBtnDisabled(dom.submitBtn, true);
    } else if (allDone) {
      dom.submitBtn.textContent = t("Xong");
      setBtnDisabled(dom.submitBtn, false);
    } else if (counts.eligible > 0) {
      if (counts.retryEligible > 0 && counts.ready === 0) {
        dom.submitBtn.textContent = t("Thử lại {count} giọng lỗi", { count: counts.retryEligible });
      } else if (counts.saved > 0) {
        dom.submitBtn.textContent = t("Lưu {count} giọng còn lại", { count: counts.eligible });
      } else {
        dom.submitBtn.textContent = t("Lưu {count} giọng", { count: counts.eligible });
      }
      setBtnDisabled(dom.submitBtn, false);
    } else {
      dom.submitBtn.textContent = t("Lưu hàng loạt");
      setBtnDisabled(dom.submitBtn, true);
    }

    renderProgress();
    renderBanner();
  }

  function renderAll() {
    if (!dom.dialog) return;
    updateStaticChromeText();
    renderReviewRowsInPlace();
    renderSummaryAndFooter();
  }

  function notifyHostBusyChange() {
    if (!host) return;
    if (typeof host.onBusyChange === "function") {
      host.onBusyChange(state.busy);
    }
  }

  function appendParsedRows(newRows, { fromDir = false } = {}) {
    if (!newRows || newRows.length === 0) {
      if (fromDir) {
        state.banner = { tone: "warning", kind: "empty_folder" };
        renderBanner();
      }
      return;
    }
    state.banner = null;
    for (const row of newRows) {
      state.rows.push(row);
    }
    revalidateAllRows();
    renderAll();
  }

  async function handleBatchSubmit(event) {
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    if (state.busy) return;

    revalidateAllRows();
    const preCounts = computeSummaryCounts();
    if (isAllSavedComplete(preCounts)) {
      close({ restoreFocus: true });
      return;
    }

    const queue = state.rows.filter((row) => row.eligible && row.saveState !== "saved");
    if (queue.length === 0) {
      state.banner = { tone: "error", kind: "no_eligible" };
      renderAll();
      return;
    }

    state.busy = true;
    state.banner = null;
    state.progress = { current: 0, total: queue.length, activeName: normalizeVoiceName(queue[0].name) };
    for (const row of queue) {
      row.saveState = "queued";
      row.serverError = "";
      row.serverErrorCode = "";
    }
    notifyHostBusyChange();
    renderAll();

    const createdVoices = [];
    let failedInRun = 0;
    let uncertainInRun = 0;
    let sawServerConflictOrUncertain = false;

    for (let i = 0; i < queue.length; i += 1) {
      const row = queue[i];
      const cleanName = normalizeVoiceName(row.name);
      row.name = cleanName;
      row.saveState = "saving";
      state.progress = { current: i, total: queue.length, activeName: cleanName };
      renderReviewRowsInPlace();
      renderProgress();

      const formData = new FormData();
      formData.append("name", cleanName);
      for (const item of row.neutral) {
        formData.append("neutral", item.file, item.baseName);
      }
      for (const emo of OPTIONAL_EMOTIONS) {
        const list = row.optional[emo] || [];
        if (list.length === 1) {
          formData.append(emo, list[0].file, list[0].baseName);
        }
      }

      try {
        const resp = await host.apiRequest("/api/tts/omnivoice/voices", {
          method: "POST",
          body: formData,
        });
        const respVoice = resp && resp.voice && typeof resp.voice === "object" ? resp.voice : null;
        const respId = (respVoice && respVoice.id ? String(respVoice.id) : "") || cleanName;
        const respLabel = (respVoice && respVoice.label ? String(respVoice.label) : "") || cleanName;
        const respLang = (respVoice && respVoice.language ? String(respVoice.language) : "") || "";
        const respCount = resp && Number.isInteger(resp.count) ? resp.count : null;

        row.saveState = "saved";
        row.savedVoice = { id: respId, label: respLabel, language: respLang };
        row.serverError = "";
        row.serverErrorCode = "";
        createdVoices.push(row.savedVoice);

        if (respId && typeof host.invalidateOmniVoiceDetail === "function") {
          host.invalidateOmniVoiceDetail(respId);
        }
        if (typeof host.upsertVoiceInCatalog === "function") {
          host.upsertVoiceInCatalog(
            "omnivoice",
            row.savedVoice,
            respCount,
            { select: state.originCtx.origin === "settings" },
          );
        }
      } catch (err) {
        const status = err && Number.isInteger(err.status) ? err.status : 0;
        const code = (err && err.code) ? String(err.code) : "";
        if (status >= 400) {
          row.saveState = "failed";
          row.serverErrorCode = code || "http_error";
          row.serverError = (err && err.message) ? String(err.message) : t("Không thể thêm giọng OmniVoice.");
          failedInRun += 1;
          if (status === 409) {
            sawServerConflictOrUncertain = true;
          }
        } else {
          row.saveState = "uncertain";
          row.serverErrorCode = "uncertain";
          row.serverError = (err && err.message) ? String(err.message) : "";
          uncertainInRun += 1;
          sawServerConflictOrUncertain = true;
        }
      }

      state.progress = { current: i + 1, total: queue.length, activeName: cleanName };
      renderReviewRowsInPlace();
      renderProgress();
    }

    // Immediate catalog, library count & active project refresh.
    if (createdVoices.length > 0 || sawServerConflictOrUncertain) {
      if (typeof host.ensureVoiceCatalogLoaded === "function") {
        await host.ensureVoiceCatalogLoaded("omnivoice", { force: true }).catch(() => null);
      }
      if (typeof host.renderSettingsVoiceLibrary === "function") {
        host.renderSettingsVoiceLibrary();
      }
    }

    if (createdVoices.length > 0) {
      if (state.originCtx.origin === "settings" && typeof host.setSettingsOmniFeedback === "function") {
        host.setSettingsOmniFeedback(
          "Đã thêm xong {count} giọng vào thư viện OmniVoice.",
          { count: createdVoices.length },
          "success",
        );
      }
      if (typeof host.refreshActiveOmniProjectAfterMutation === "function") {
        const lastCreated = createdVoices[createdVoices.length - 1];
        const res = await host.refreshActiveOmniProjectAfterMutation(state.originCtx, lastCreated).catch(() => null);
        if (res && res.focusedVoiceSelect) {
          state.focusedVoiceSelectOnClose = true;
        }
      }
    }

    state.busy = false;
    revalidateAllRows();
    const postCounts = computeSummaryCounts();
    const problemCount = failedInRun + uncertainInRun;

    if (createdVoices.length > 0 && problemCount === 0) {
      state.banner = { tone: "success", kind: "all_saved", params: { saved: postCounts.saved } };
      if (typeof host.showToast === "function") {
        host.showToast(t("Đã thêm xong {count} giọng vào thư viện OmniVoice.", { count: createdVoices.length }), "success");
      }
    } else if (createdVoices.length > 0 && problemCount > 0) {
      state.banner = {
        tone: "warning",
        kind: "partial_saved",
        params: { saved: createdVoices.length, failed: problemCount },
      };
      if (typeof host.showToast === "function") {
        host.showToast(
          t(
            "Đã thêm {saved} giọng; còn {failed} giọng gặp lỗi. Bạn có thể sửa tên hoặc bấm Thử lại để chỉ gửi các dòng lỗi.",
            { saved: createdVoices.length, failed: problemCount },
          ),
          "warning",
        );
      }
    } else if (problemCount > 0) {
      state.banner = { tone: "error", kind: "all_failed", params: { failed: problemCount } };
    }

    notifyHostBusyChange();
    renderAll();

    if (host && typeof host.safeFocus === "function") {
      if (isAllSavedComplete(postCounts)) {
        host.safeFocus(dom.submitBtn);
      } else {
        const firstProblemRow = dom.reviewList.querySelector(
          ".omni-batch-row.is-failed .omni-batch-row-name, .omni-batch-row.is-uncertain .omni-batch-row-name",
        );
        host.safeFocus(firstProblemRow || dom.submitBtn || dom.cancelBtn);
      }
    }
  }

  function resetState() {
    state.rows = [];
    state.busy = false;
    state.progress = { current: 0, total: 0, activeName: "" };
    state.banner = null;
    state.focusedVoiceSelectOnClose = false;
    if (dom.filesInput) {
      try {
        dom.filesInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
    }
    if (dom.dirInput) {
      try {
        dom.dirInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
    }
  }

  function wireDialogEvents() {
    dom.pickFilesBtn.addEventListener("click", () => {
      if (state.busy) return;
      dom.filesInput.click();
    });
    dom.pickDirBtn.addEventListener("click", () => {
      if (state.busy || !state.dirSupported) return;
      dom.dirInput.click();
    });
    dom.filesInput.addEventListener("change", () => {
      if (state.busy) return;
      const picked = dom.filesInput.files ? Array.from(dom.filesInput.files) : [];
      try {
        dom.filesInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
      if (picked.length > 0) {
        appendParsedRows(parseFlatFiles(picked), { fromDir: false });
      }
    });
    dom.dirInput.addEventListener("change", () => {
      if (state.busy) return;
      const picked = dom.dirInput.files ? Array.from(dom.dirInput.files) : [];
      try {
        dom.dirInput.value = "";
      } catch (_err) {
        // Ignore read-only stub.
      }
      if (picked.length > 0) {
        appendParsedRows(parseDirectoryFiles(picked), { fromDir: true });
      }
    });
    dom.clearBtn.addEventListener("click", () => {
      if (state.busy) return;
      resetState();
      renderAll();
      if (host && typeof host.safeFocus === "function") {
        host.safeFocus(dom.pickFilesBtn);
      }
    });
    dom.form.addEventListener("submit", handleBatchSubmit);
    dom.cancelBtn.addEventListener("click", () => {
      if (state.busy) return;
      close({ restoreFocus: true });
    });
    dom.dialog.addEventListener("cancel", (event) => {
      if (event && typeof event.preventDefault === "function") event.preventDefault();
      if (state.busy) return;
      close({ restoreFocus: true });
    });
  }

  function open({ origin = "settings", originCtx = null, opener = null } = {}) {
    if (!initialized || !host) return;
    if (state.busy) return;
    if (typeof host.isOtherMutationBusy === "function" && host.isOtherMutationBusy()) return;

    buildDialogDom();
    if (!dom.dialog) return;

    state.originCtx = originCtx
      ? Object.assign({}, originCtx)
      : { origin: String(origin || "settings") };
    resetState();
    revalidateAllRows();
    renderAll();

    // Ensure OmniVoice catalog is loaded in background (read-only) so existing-voice duplicate check is accurate.
    if (typeof host.ensureVoiceCatalogLoaded === "function") {
      host.ensureVoiceCatalogLoaded("omnivoice", { force: false, background: true })
        .then(() => {
          if (dom.dialog && dom.dialog.open) {
            revalidateAllRows();
            renderReviewRowsInPlace();
            renderSummaryAndFooter();
          }
        })
        .catch(() => {});
    }

    host.openModalWithReturnFocus(dom.dialog, {
      opener,
      initialFocus: dom.pickFilesBtn,
    });
  }

  function close({ restoreFocus = true } = {}) {
    if (!dom.dialog) return;
    const focusVoiceSelect = Boolean(restoreFocus && state.focusedVoiceSelectOnClose);
    state.originCtx = { origin: "settings" };
    resetState();
    renderAll();
    if (host && typeof host.closeModalAndRestoreFocus === "function") {
      host.closeModalAndRestoreFocus(dom.dialog, { restoreFocus: restoreFocus && !focusVoiceSelect });
    } else if (dom.dialog.open) {
      dom.dialog.close();
    }
    if (focusVoiceSelect && host && typeof host.focusVoiceDialogSelect === "function") {
      host.focusVoiceDialogSelect();
    }
  }

  function rerenderLocalized() {
    if (!dom.dialog || !dom.dialog.open) return;
    revalidateAllRows();
    renderAll();
  }

  function isBusy() {
    return Boolean(state.busy);
  }

  function isOpen() {
    return Boolean(dom.dialog && dom.dialog.open);
  }

  function init(hostAdapter) {
    host = hostAdapter;
    initialized = true;
  }

  // Register translations eagerly if StudioI18n is already present.
  registerI18nCatalog();

  globalObj.StoryOmniBatch = {
    init,
    open,
    close,
    isBusy,
    isOpen,
    rerenderLocalized,
    _internals: {
      classifyEmotionFilename,
      sortNeutralEntries,
      validateVoiceName,
      parseFlatFiles,
      parseDirectoryFiles,
      supportsDirectoryPicker,
    },
  };
})();
