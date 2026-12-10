# Kiểm thử luồng nghiệp vụ, bảo mật HTTP & tiền phát hành

Dùng tài liệu này khi QA chạm cấu hình AI/TTS, luồng Studio 5 bước / chế độ Nhanh & dự án cũ, khóa dự án, thư viện cũ, bảo mật HTTP cục bộ hoặc rà soát trước release.

## 1. Cài đặt, thông tin xác thực & cấp quyền AI

- **Lưu trữ không ghi plaintext secret:**
  Cấu hình dùng chung lưu tại `<library_dir>/web-settings.json` (không chứa API key); khóa API lưu trong Windows Credential Manager theo URL chuẩn hóa.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py -k "no_plaintext_secrets or no_secret_or_path_leak"
  ```
- **Cấp quyền AI (Consent) & chống gửi yêu cầu cũ (Stale Guard):**
  - Lần gửi đầu tiên của dự án hoặc khi đổi địa chỉ endpoint chuẩn hóa (`base_url`) phải hỏi xác nhận tường minh, hiển thị rõ phạm vi prescan (kể cả khi chạy một chương nhưng cần prescan tập) và giữ đúng phạm vi đang chọn (`volume_id` hoặc toàn bộ).
  - Quyền đã cấp lưu theo cặp dự án + endpoint chuẩn hóa, **nhưng** hộp thoại xác nhận hoặc lệnh chạy đóng băng với `endpoint`, `model`, `scope` hoặc `run_number` cũ phải bị từ chối khi trạng thái thay đổi (`stale`) và gửi **0** yêu cầu AI.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py tests/test_web_studio.py -k "consent or stale_endpoint or stale_scope"
  ```
- **Không tự động gửi lại khi `uncertain`:**
  Khi yêu cầu AI bị gián đoạn sau khi đã gửi (chưa rõ máy chủ đã xử lý hay chưa), luồng phải dừng ở trạng thái `uncertain` chờ xác nhận thủ công qua `retry_token` dùng một lần, không tự retry.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py tests/test_web_studio.py -k "uncertain"
  ```

## 2. Studio 5 bước, tương thích Nhanh/dự án cũ, khóa dự án & thư viện cũ

- **Studio 5 bước & tương thích dự án cũ / Nhanh:**
  - Giao diện hợp nhất theo **Studio 5 bước** (phân tích → dịch → gán giọng → tạo audio → ghép audio): cô lập phụ thuộc theo từng phase (phase cục bộ không đòi quyền AI/credential), đồng bộ tiến độ/5 tab (`test_phase_progress.py`), chạy lại chọn lọc từng phase (`test_phase_rerun.py`), đối chiếu dịch song ngữ Phase 2 (`test_phase_translation.py`), gán/khóa/nghe thử giọng Phase 3 kiểm `stale_voice_revision` (`test_phase_voices.py`), sửa thoại bảo toàn bản dịch đã trả phí, chuyển đổi bản chạy (`runs`) và mở dự án cũ chỉ đọc mà không làm thay đổi bản sửa tay.
  - Các endpoint chỉnh sửa Chuyên nghiệp/đổi mode cũ (`/mode`, `/review`, `/phases/approve`, `/spans/...`, `/characters`, `/address-rules`, `/glossary`, `/pov`) đã gỡ bỏ và phải trả `404`; luồng Nhanh (`tests/test_quick_experience.py`, `tests/test_quick_project.py`) và kiểm tra `POST /run` vẫn được giữ tương thích.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web_studio.py
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_phase_progress.py tests/test_phase_rerun.py tests/test_phase_translation.py tests/test_phase_voices.py
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py -k "edit_mode_preserved or quick_run_rejects"
  ```
- **Khóa dự án & đồng thời ghi/xoá:**
  Dự án đang có `.project.lock` vẫn đọc/nghe được nhưng chặn thao tác ghi; gán giọng kiểm `stale_voice_revision`; xoá dự án đồng thời hoặc đang có tác vụ ghi/stream âm thanh không làm hỏng dữ liệu.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py tests/test_web_studio.py -k "project_lock or concurrent_deletes or voices_assign_lock"
  ```
- **Thư viện cũ & độ tươi audio / Range streaming:**
  - Tương thích cấu hình desktop/legacy (`QSettings`), DB cũ `v7`/`v11` (mở chỉ đọc không gây thay đổi dữ liệu bền vững: với fixture không ở chế độ WAL như `journal_mode=DELETE` trong `test_readonly_legacy_v7_and_v11_db_never_mutates_and_gates_reader` sẽ không tạo `-wal`/`-shm`; với kho SQLite vốn ở chế độ `WAL`, SQLite vẫn có thể tạo sidecar `-wal`/`-shm` phía đọc khi mở `?mode=ro` mà không ghi đổi dữ liệu) và dự án cũ chỉ còn tệp gộp (*Chỉ có trong tệp gộp*), trong khi luồng web mới giữ cả MP3 chương và MP3 gộp đúng phạm vi.
  - Đổi giọng chỉ làm cũ phạm vi bị ảnh hưởng (khóa giọng không làm cũ audio); phát MP3 hỗ trợ `Range` (`206 Partial Content` / `416`), timeline cues và waveform peaks.
  - Test ghép có thể dùng byte giả nếu thiếu FFmpeg. Để xác nhận đầu ra dùng được, kiểm tra `libmp3lame`, giải mã tệp đã ghép bằng FFmpeg và kiểm đúng thứ tự chương, phạm vi tập cùng khả năng tua.
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_legacy_runs.py tests/test_audio_exports.py
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py -k "audio_streaming or legacy_merged_only or legacy_qsettings"
  ```

## 3. Kiểm tra bảo mật HTTP cục bộ (chỉ dùng test phòng thủ sẵn có)

Xác minh chỉ lắng nghe `127.0.0.1`, kiểm tra `Host`/`Origin`/`Referer`/`Sec-Fetch-Site`, mã CSRF theo phiên, giới hạn tải lên EPUB/PDF, chặn path traversal/symlink khi xoá hoặc truy cập `/assets/` và từ chối `404` cho các route Chuyên nghiệp đã gỡ qua bộ test phòng thủ:

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_web.py tests/test_web_studio.py -k "loopback or csrf or limits_cleanup or http_security or removed_pro_edit_routes"
```

Chỉ dùng các bài kiểm thử phòng thủ có sẵn; không viết mã khai thác hoặc kịch bản tấn công ngoài phạm vi này.

## 4. Danh mục kiểm chứng tiền phát hành (Pre-release)

1. **Wheel sạch, không còn Qt/EXE:**
   - Chép `pyproject.toml` và `src/` hiện tại vào thư mục tạm. Chạy `python -m pip wheel --no-deps` trên bản sao, rồi cài wheel vào một venv sạch. Chạy từ ngoài repo để chắc chắn lệnh dùng wheel thay vì mã nguồn trong checkout.
   - Soi danh sách tệp trong `.whl` bằng `zipfile`:
     - Không có phụ thuộc/mã `PySide6`, `PySide6-Fluent-Widgets` hay đóng gói `.exe`/`PyInstaller` (kiểm thêm `tests/test_web.py -k no_qt_import`).
     - Có đầy đủ tài nguyên cục bộ trong `story_audiobook/web/static/` (phục vụ công khai tại `/assets/`) khớp `index.html` và `_STATIC_ASSETS` ở `src/story_audiobook/web/routers/` / `src/story_audiobook/web/app.py` (gồm thư mục `components/` với các tài nguyên Sakuga `sakuga-core.js`, `sakuga-slider.js`, `sakuga-tokens.css`, `sakuga-controls.css` và `demo.*`, cùng gói `studio-react.js` dựng từ `frontend/src/`) cùng tệp bản quyền `sakuga-fx.LICENSE.txt` (khớp MIT trong `THIRD_PARTY_NOTICES.md`; đường dẫn HTTP `/assets/sakuga-fx.LICENSE.txt` vẫn phải trả `404`). Không đóng gói hay phục vụ `vendor/sakuga-vfx/radio.js` (chỉ dùng tham chiếu cho `tests/test_sakuga_visual_acceptance.py`) và không còn liên kết/phục vụ tài nguyên đã gỡ như `review.js`, `review.css`, `anime-listening.webp`.
2. **Hai đường dẫn module & console script:**
   Trong venv sạch, xác nhận `python -m story_audiobook --help`, `python -m story_audiobook.web --help` và `story-audiobook --help` thoát mã `0` và in được tiếng Việt qua đầu ra chuyển hướng. Khởi động `story-audiobook --port 0 --library` với đường dẫn thư viện tạm để kiểm tra trang, icon và các tệp JS/CSS tải từ gói đã cài. Test liên quan ở `tests/test_web.py -k cli_help_utf8_piped_stdout`.
3. **Fixture thư viện cũ:**
   Chạy `tests/test_legacy_runs.py`, ca `legacy_merged_only` / `legacy_qsettings` trong `tests/test_web.py` và `readonly_legacy_v7_and_v11` trong `tests/test_web_studio.py` trên fixture tạm để chắc chắn dự án từ bản cũ mở, nghe và tiếp tục an toàn.
