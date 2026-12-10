# Kiểm thử trình duyệt (`agent-browser`), đối chiếu Figma & chẩn đoán Sakuga VFX

Dùng tài liệu này khi QA chạm giao diện web (`frontend/src/` và tài nguyên tĩnh dựng sẵn `src/story_audiobook/web/static/`, phục vụ tại `/assets/`), hành vi DOM/CSS/CSP, đối chiếu thiết kế Figma, bố cục responsive hoặc lỗi hiển thị/VFX (như "chưa thấy vfx").

## 1. Dựng máy chủ web cô lập & chạy bộ E2E bắt buộc

- Sau thay đổi giao diện, chạy bộ E2E theo [hướng dẫn chính](../SKILL.md). Bộ này kiểm tra nhập EPUB, Studio 5 bước với AI/TTS giả lập, trình phát, giọng đọc, xoá dự án, responsive, Sakuga VFX và cổng đối chiếu trực quan Sakuga. Khi khoanh vùng từng màn hình phase, bổ sung `tests/test_phase_progress.py`, `tests/test_phase_translation.py` hoặc `tests/test_phase_voices.py`.
- Để thử tương tác bằng `agent-browser`, chạy máy chủ trên cổng động với thư viện tạm. Giữ lại URL máy chủ và đường dẫn thư mục ảnh cho các lệnh tiếp theo.
  - **Một cửa sổ PowerShell.** Chạy máy chủ ở chế độ nền và đọc URL từ log.
    ```powershell
    $qaRoot = Join-Path ([IO.Path]::GetTempPath()) ('story-qa-' + [Guid]::NewGuid().ToString('N'))
    $qaLib  = Join-Path $qaRoot 'lib'
    $shots  = Join-Path $qaRoot 'shots'
    $srvOut = Join-Path $qaRoot 'server.out.log'
    $srvErr = Join-Path $qaRoot 'server.err.log'
    New-Item -ItemType Directory -Path $qaLib, $shots -Force | Out-Null

    $srv = Start-Process -FilePath .\.venv\Scripts\python.exe `
      -ArgumentList @('-m', 'story_audiobook', '--port', '0', '--library', ('"' + $qaLib + '"')) `
      -RedirectStandardOutput $srvOut -RedirectStandardError $srvErr -PassThru -WindowStyle Hidden

    $qaUrl = $null
    for ($i = 0; $i -lt 40 -and -not $qaUrl; $i++) {
      Start-Sleep -Milliseconds 250
      if (Test-Path $srvOut) {
        $m = Select-String -Path $srvOut -Pattern 'http://127\.0\.0\.1:\d+' | Select-Object -First 1
        if ($m) { $qaUrl = $m.Matches[0].Value }
      }
    }
    if (-not $qaUrl) {
      if (-not $srv.HasExited) { Stop-Process -Id $srv.Id }
      throw "Xem lỗi khởi động ở $srvErr"
    }
    ```
  - **Hai terminal.** Trong terminal 1, tạo `$qaLib` dưới `$env:TEMP` rồi chạy `.\.venv\Scripts\python.exe -m story_audiobook --port 0 --library $qaLib`. Trong terminal 2, gán URL máy chủ in ra cho `$qaUrl` và tạo `$shots` ở thư mục tạm để lưu ảnh. Các biến PowerShell chỉ tồn tại trong terminal đã tạo chúng.

Với Windows PowerShell 5.1, đặt `[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)` trong terminal chạy `agent-browser` để đọc đúng nhãn tiếng Việt từ snapshot.

## 2. Kiểm tra giao diện bằng Vercel `agent-browser`

### Quy ước phiên & công cụ

- Tạo một phiên riêng cho mỗi lượt QA. Dùng cùng giá trị `session` cho MCP và `--session` cho CLI, kể cả khi hai lượt QA chạy song song trong cùng repo. Nếu công cụ chạy mỗi lệnh bằng một shell mới, truyền lại giá trị `$s`, `$qaUrl` và `$shots`.
  ```powershell
  $s = 'storyqa-' + [Guid]::NewGuid().ToString('N')
  ```
- **Công cụ MCP `core` đã xác minh của `agent-browser 0.45` (và lệnh CLI tương đương):**
  - Mở trang & chờ DOM/tài nguyên ổn định:
    - MCP: `agent_browser_open(session, url)` → `agent_browser_wait_for_load(session, state="load")` → `agent_browser_wait_for_selector(session, selector="#studio", state="visible")` (hoặc `agent_browser_wait_for_text`), và kiểm tra `customElements.get("sakuga-button")` qua `agent_browser_eval` nếu cần.
    - CLI:
      ```powershell
      agent-browser --session $s open $qaUrl
      agent-browser --session $s wait --load load
      agent-browser --session $s wait "#studio" --state visible
      agent-browser --session $s wait --fn "Boolean(customElements.get('sakuga-button')) && document.fonts.status === 'loaded'"
      ```
  - Lấy snapshot accessibility mới trước khi tương tác (không tái sử dụng `@eN` cũ sau khi DOM thay đổi hoặc điều hướng):
    - MCP: `agent_browser_snapshot(session, interactive=true)` → `agent_browser_click` / `agent_browser_fill` / `agent_browser_type` / `agent_browser_select` / `agent_browser_press` / `agent_browser_scroll` → gọi lại `agent_browser_snapshot` sau tương tác.
    - CLI:
      ```powershell
      agent-browser --session $s snapshot -i
      # Ví dụ khi snapshot vừa trả về ref e3 cho nút cần thử
      agent-browser --session $s screenshot "$shots\before.png"
      agent-browser --session $s click '@e3'
      agent-browser --session $s snapshot -i
      agent-browser --session $s screenshot "$shots\after.png"
      ```
  - Qua MCP, truyền đường dẫn tuyệt đối cho `agent_browser_screenshot`. Đặt tên ảnh theo viewport và trạng thái. Khi đối chiếu với Figma, chụp viewport ở trạng thái ổn định với `annotate=false`.

### Chẩn đoán console, lỗi JS, network/HTTP, CSP & đổi viewport/media

- Profile MCP mặc định (`core`) của `agent-browser 0.45` **không** nạp các tool thuộc nhóm `debug` (`agent_browser_console`, `agent_browser_errors`), `network` (`agent_browser_network_requests`) và `mobile` (`agent_browser_set_viewport`, `agent_browser_set_media`). Khi các tool MCP này không có sẵn, gọi trực tiếp CLI với **cùng `--session $s`** (dùng chung daemon):
  ```powershell
  agent-browser --session $s console
  agent-browser --session $s errors
  agent-browser --session $s network requests
  agent-browser --session $s network requests --status 400-599
  ```
- **Tiêu chí kỹ thuật bắt buộc:**
  - **Console & CSP:** 0 ngoại lệ JS chưa bắt, 0 `console.error`, 0 vi phạm `Content-Security-Policy`. `src/story_audiobook/web/middleware.py` (gắn trên `src/story_audiobook/web/app.py`) khóa chặt `script-src 'self'` và `style-src 'self'` (không còn hash `sha256-`, không `<style>` inline).
  - **HTTP.** Kiểm tra các tài nguyên của màn hình đang thử và yêu cầu API của thao tác. Ghi lại lỗi tải, đường dẫn và mã HTTP bất thường. Bộ test tĩnh kiểm riêng các đường dẫn phục vụ và đường dẫn bản quyền trả `404`.
- **Kiểm tra viewport responsive (khi thay đổi ảnh hưởng bố cục/CSS):**
  ```powershell
  # Desktop 1440x900: đủ 4 cột, không tràn ngang
  agent-browser --session $s set viewport 1440 900
  agent-browser --session $s screenshot "$shots\desktop-1440.png"

  # Tablet 960x600: nút #output-toggle-btn mở/đóng drawer (kể cả phím Escape), không tràn ngang
  agent-browser --session $s set viewport 960 600
  agent-browser --session $s snapshot -i
  agent-browser --session $s screenshot "$shots\tablet-960.png"

  # Mobile 390x844 (scale 2): kiểm #rail-toggle-btn, #mobile-output-btn, #mobile-setup-btn, #listening-dock, 0px tràn ngang
  agent-browser --session $s set viewport 390 844 2
  agent-browser --session $s snapshot -i
  agent-browser --session $s screenshot "$shots\mobile-390.png"
  ```
  Đánh giá bằng quan sát thực tế (tràn ngang `document.documentElement.scrollWidth > window.innerWidth`, che khuất nút, cắt chữ tiếng Việt), không áp tiêu chí hình thức.

### Dọn dẹp bắt buộc & xử lý khi thiếu `agent-browser`

- Kể cả khi một bước thất bại, đóng đúng phiên qua `agent_browser_close` hoặc `agent-browser --session $s close`. Với máy chủ chạy nền, dùng `if (-not $srv.HasExited) { Stop-Process -Id $srv.Id }`. Với hai terminal, nhấn `Ctrl+C` ở terminal 1. Xóa thư viện tạm sau khi máy chủ dừng và giữ ảnh cần dẫn trong báo cáo.
- **Nếu thiếu `agent-browser` (cả MCP lẫn CLI):** Chỉ báo cáo các kết quả đã chạy được thực tế (ví dụ `.\scripts\test-web-e2e.ps1` qua Chrome/Edge CDP nếu có) và ghi rõ phần kiểm thử tương tác `agent-browser` là **Unverified** kèm nguyên nhân; tuyệt đối không báo đạt ngầm.

## 3. Đối chiếu thiết kế Figma chỉ đọc qua Figma MCP

- Dùng link frame trong yêu cầu hoặc tài liệu thiết kế của dự án. Giữ file Figma ở chế độ chỉ đọc, lưu ảnh thực tế của ứng dụng ở máy cục bộ. Nếu link chỉ mở cả file và chưa xác định được frame, ghi rõ phần tham chiếu còn thiếu.
- **Lấy `fileKey` và chuẩn hóa `nodeId` an toàn từ URL frame được dẫn:**
  - Từ URL kiểu `https://www.figma.com/design/<fileKey>/<name>?node-id=12-34` (hoặc `/file/<fileKey>/...`; với URL nhánh `/design/<fileKey>/branch/<branchKey>/...`, dùng `<branchKey>` làm `fileKey`).
  - Giải mã `node-id` trong query. Chỉ đổi dạng hai số `12-34` thành `12:34`. Giữ nguyên `12:34` đã giải mã và các ID phức hợp do Figma trả về.
- **Trình tự gọi Figma MCP chỉ đọc:**
  1. Gọi `get_design_context(fileKey, nodeId)` và `get_screenshot(fileKey, nodeId)` để lấy cấu trúc thiết kế và ảnh tham chiếu.
  2. Chỉ gọi `get_metadata(fileKey, nodeId)` (khi cây node lớn cần tìm node con) hoặc `get_variable_defs(fileKey, nodeId)` (khi cần đối chiếu token/biến màu sắc, kích thước) lúc thật sự cần thiết.
- **So sánh cùng trạng thái và kích thước.**
  - Thiết lập đúng viewport, tỷ lệ hiển thị và trạng thái UI (trống / có dự án / modal / drawer / tab đang chọn) trên `agent-browser` khớp với frame Figma trước khi chụp ảnh đối chiếu.
  - So sánh có bằng chứng đo được trên 4 nhóm:
    1. **Bố cục & khoảng cách:** số cột, căn gióng, padding/gap, vùng cuộn và vị trí neo.
    2. **Kiểu chữ:** font/fallback, cỡ chữ, độ đậm, line-height, xuống dòng/cắt `ellipsis`.
    3. **Màu sắc & biến thể:** nền, viền, chữ, độ tương phản, trạng thái active/hover/disabled và token `--sk-*`.
    4. **Cắt xén & tràn:** dấu tiếng Việt bị cắt, icon/nút chồng lấn, tràn khung nhìn.
  - Khi cần đo, dùng `agent-browser --session $s get box '#reader-pane'` hoặc `get styles` với selector của phần tử liên quan. So khớp theo pixel CSS, ghi lại DPR khi ảnh PNG có kích thước khác viewport. Trong báo cáo, ghép link frame, viewport/trạng thái, ảnh trình duyệt và số đo kỳ vọng/thực tế cho từng sai lệch.
- **Khi không đối chiếu được Figma:** Nếu không có link frame Figma, mất quyền truy cập, hoặc Figma MCP không khả dụng/lỗi kết nối: **tiếp tục** kiểm thử đầy đủ bằng `agent-browser` và `.\scripts\test-web-e2e.ps1`, rồi đánh dấu **chỉ mục đối chiếu thiết kế** là **Unverified** kèm lý do cụ thể. Việc phát hiện được tool Figma MCP hay kết nối được server **không** được tính là bằng chứng đạt độ khớp thiết kế.

## 4. Chẩn đoán Sakuga VFX

### Lệnh tự động chạy trước

```powershell
.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_sakuga_vfx.py -k headless_chrome
.\.venv\Scripts\python.exe -m pytest -q -rs tests/test_sakuga_visual_acceptance.py
```

- `tests/test_sakuga_vfx.py`: ca `-k headless_chrome` chạy `test_sakuga_headless_chrome_csp_import_playback_and_reduced_motion` và `test_sakuga_components_headless_chrome`. Chạy cả tệp để kiểm đủ đóng gói MIT, CSP `style-src 'self'`, cú pháp JS, Node harness và 9 Web Components trên `/assets/components/demo.html`.
- `tests/test_sakuga_visual_acceptance.py` (cổng phát hành kèm `tests/e2e/sakuga_visual_acceptance.mjs`, không thêm phụ thuộc công cụ): đặt `STORY_E2E_ARTIFACT_DIR` tới thư mục ngoài repo khi cần giữ frame sheet ghép cặp và JSON metrics. Cổng này xác minh:
  - Đối chiếu trực quan chính thức theo từng thành phần với bản gốc Sakuga đã kiểm băm (`<sakuga-action>` với `button.js` biến thể `secondary`; `<sakuga-choice-row>` ở cả nút `button[aria-current]` và radio gốc với `vendor/sakuga-vfx/radio.js` chỉ dùng tham chiếu, không đóng gói/phục vụ HTTP).
  - Byte và ngữ cảnh trình duyệt độc lập ở cùng hình học tại viewport `1440` và `390`, kèm tự đối chiếu (self-parity) và các ca đối chứng âm (negative controls) buộc thất bại khi hiệu ứng bị bỏ sót, trễ nhịp, lệch màu/vị trí hoặc mất khói/chữ cuối.
  - Đầu vào đáng tin cậy qua chuột, bàn phím (`Enter`/`Space`) và chạm cảm ứng (touch), trạng thái disabled, `prefers-reduced-motion: reduce`, và tải lại/trạng thái nghỉ yên tĩnh trên Studio thật ở `1440` và `390`.
  - Bám trực tiếp cổng đã phát hành; không sao chép ngưỡng chấm điểm vào tài liệu hay báo cáo.

### Kiểm chứng sự kiện thật (theo `frontend/src/shared/sakuga/feedback.jsx` & `frontend/src/features/studio/`)

1. **Tải trang / Refresh (trạng thái nghỉ):** Kiểm tra `window.SakugaFX === window.StoryAudiobookSakugaFX`, `window.StoryAudiobookSakugaFX.isRunning === false` và `window.StoryAudiobookSakugaFX.canvas === null`.
2. **Nhập EPUB/PDF nhỏ / Thêm tập:**
   - Chọn tệp trong hộp thoại file picker **một mình không kích hoạt VFX**.
   - Hiệu ứng (`burst` + `shards`, ~280–420 ms) chỉ bắn sau khi `POST /api/projects/import` hoặc `POST /api/projects/{id}/volumes` trả thành công và neo cạnh `#toast-banner` đang hiển thị.
3. **Phát MP3 hợp lệ hiện hành:**
   - Hiệu ứng (`ring` + `kira`, ~340–400 ms) chỉ bắn **một lần** cho mỗi nguồn đã chọn khi sự kiện native `playing` của `<audio id="audio-player">` xảy ra.
   - Phát lỗi / promise `play()` bị từ chối, tạm dừng rồi phát tiếp, hoặc rebuffer đều **không** lặp hiệu ứng.
4. **Hoàn tất chạy nền trong cùng phạm vi:**
   - Chỉ bắn (`burst` + `kira`, ~300–420 ms, neo `#phase-strip`) khi phiên đang mở đã quan sát chính `(project.id, run_number, selected_volume_id, job.started_at)` chuyển từ `job.active === true` sang `job.status === "completed"` với phase 5 (`merge_export`) / đủ 5 phase ở trạng thái `done` (hoặc tương thích cũ `action === "finished"` và `current_audio_chapters >= included_chapters`).
   - Tải lại dự án đã xong từ trước hoặc poll lặp lại cùng job **không** bắn hiệu ứng.

### Reduced Motion, khả năng truy cập & tương tác

- **`prefers-reduced-motion: reduce` (bật từ đầu hoặc đổi giữa chừng qua `agent-browser --session $s set media light reduced-motion`):**
  Kiểm tra `window.StoryAudiobookSakugaFX.calm === true`, hủy `requestAnimationFrame`, dọn hạt và gỡ `canvas.sakuga-fx.story-audiobook-sakuga-fx` khỏi DOM ngay; âm lượng trên `<sakuga-slider id="player-volume-slider">` vẫn đổi bình thường.
- **Chuyển động thường & xuyên tương tác:**
  Kiểm tra dùng chung một lớp phủ lười khởi tạo (`canvas.sakuga-fx.story-audiobook-sakuga-fx` với `aria-hidden="true"`, `position: fixed`, `pointer-events: none`, tự reparent vào `<dialog[open]>` khi mở modal). Thử bấm chuột và điều hướng bàn phím tới nút bên dưới.
- **Thanh âm lượng Sakuga (`<sakuga-slider id="player-volume-slider">` trong `#volume-popover`), 9 Web Components trên demo & `<sakuga-action>` / `<sakuga-choice-row>`:**
  Kiểm chứng qua `tests/test_sakuga_vfx.py`, `tests/test_sakuga_visual_acceptance.py` và `tests/test_web_e2e.py` cho chuột, cảm ứng, bàn phím, đồng bộ `volumechange`/mute, `FormData` và bố cục ở 390 px.

### Tiêu chuẩn bằng chứng hiển thị cho mắt người

Khi điều tra phản hồi "chưa thấy vfx", kiểm tra pixel thực tế trên canvas của đúng thao tác trong lúc hiệu ứng đang chạy:

- Bắt khung hình trong cửa sổ `~0.1–0.3s` ngay sau thời điểm kích hoạt (hoặc quay clip ngắn).
- Xác minh trên khung hình/canvas có **pixel không trong suốt thực sự được vẽ** (đọc vùng pixel hoặc ảnh chụp ngay lúc vẽ) và **vị trí neo nằm gọn trong khung nhìn hiện tại** (không bị che bởi phần tử khác, không nằm ngoài viewport).
- Với `<sakuga-action>` và `<sakuga-choice-row>`, ưu tiên dùng cổng `tests/test_sakuga_visual_acceptance.py` (cùng frame sheet/metrics xuất qua `STORY_E2E_ARTIFACT_DIR`) làm bằng chứng đối chiếu chính thức.
- Kiểm tra cài đặt giảm chuyển động của trình duyệt hoặc Windows (`prefers-reduced-motion: reduce`).
