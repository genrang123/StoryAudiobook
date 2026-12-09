---
name: story-audiobook-qa
description: Kiểm thử giao diện StoryAudiobook bằng agent-browser và đối chiếu frame thiết kế qua Figma MCP. Dùng khi kiểm tra bố cục responsive, thao tác trong Studio, Sakuga VFX, hồi quy thư viện cũ hoặc rà soát trước phát hành.
---

# StoryAudiobook QA

Với giao diện Studio, dùng `agent-browser` để thao tác trên bản web đang chạy. Khi có frame Figma tham chiếu, dùng Figma MCP để lấy thiết kế và so với ảnh trình duyệt ở cùng trạng thái.

## Ranh giới bắt buộc

- Mặc định chỉ kiểm thử và báo cáo. Chỉ sửa mã ứng dụng khi người dùng yêu cầu.
- Có thể quan sát phiên người dùng báo lỗi ở chế độ chỉ đọc. Tái hiện thao tác ghi trên thư viện tạm với `--port 0 --library`, EPUB/MP3 mẫu và AI/TTS giả lập. Dùng FFmpeg thật khi cần xác nhận chất lượng đầu ra MP3.
- Trên Figma, chỉ đọc frame hoặc tệp tham chiếu do người dùng hay dự án chỉ định.
- Kiểm tra bảo vệ HTTP trên loopback bằng các bài kiểm thử phòng thủ sẵn có.

## Chọn chế độ kiểm thử

1. **Focused QA (mặc định):** Khoanh vùng theo báo cáo của người dùng hoặc `git diff`. Chỉ chạy kiểm tra tĩnh, nhóm `pytest` liên quan, E2E trình duyệt (khi đụng web UI) và kiểm chứng `agent-browser` / Figma / VFX cho vùng bị ảnh hưởng.
2. **Full Regression:** Chạy toàn bộ suite khi người dùng yêu cầu, rà soát trước phát hành, hoặc khi thay đổi xuyên nhiều luồng như schema SQLite, điều phối tác vụ hay đóng gói.

## Lệnh kiểm chứng cốt lõi

Chạy từ thư mục gốc repo bằng môi trường `.venv`:

- **Bắt buộc sau mọi thay đổi giao diện web (theo `AGENTS.md`):**
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test-web-e2e.ps1
  ```
  Script chạy `tests/test_web_e2e.py`, `tests/test_sakuga_vfx.py` và `tests/test_sakuga_visual_acceptance.py`. Thêm `-IncludeHttpRegression` để kiểm tra cả `tests/test_web.py` và `tests/test_web_studio.py`. Dùng `-ArtifactDir` với thư mục ngoài repo khi cần giữ ảnh chụp, frame sheet và JSON metrics.
- **Đối chiếu trực quan Sakuga tập trung (khi khoanh vùng `<sakuga-action>`, `<sakuga-choice-row>` hoặc bộ so khớp VFX):**
  ```powershell
  .\.venv\Scripts\python.exe -m pytest -q -rs tests/test_sakuga_visual_acceptance.py
  ```
  Đặt `STORY_E2E_ARTIFACT_DIR` tới thư mục ngoài repo để giữ các frame sheet và JSON metrics; xem phạm vi cổng đã phát hành tại [hướng dẫn kiểm tra giao diện](references/browser-and-vfx.md).
- **Nhóm tập trung Studio theo phase (bổ sung theo vùng thay đổi):**
  `tests/test_phase_progress.py`, `tests/test_phase_rerun.py`, `tests/test_phase_translation.py`, `tests/test_phase_voices.py`.
- **Nhóm lõi pipeline/dữ liệu (bổ sung theo vùng thay đổi hoặc khi Full Regression):**
  `tests/test_workflow.py`, `tests/test_goal_runner.py`, `tests/test_series_context.py`, `tests/test_project_runs.py`, `tests/test_legacy_runs.py`, `tests/test_audio_exports.py`, `tests/test_quick_experience.py`, `tests/test_quick_project.py`.
- **Toàn bộ suite:** `.\.venv\Scripts\python.exe -m pytest -q -rs`
- **Kiểm tra tĩnh cho tệp liên quan:**
  - Theo `AGENTS.md`, chạy `pyright <tệp>` hoặc `ruff check <tệp>` cho từng tệp Python đã chỉnh sửa.
  - Chạy `node --check <tệp>` cho từng tệp JavaScript đã chỉnh sửa.
- Kiểm tra công cụ cần cho phạm vi đã chọn. Nếu thiếu công cụ hoặc thiếu quyền xem frame, tiếp tục các kiểm tra độc lập. Ghi rõ lý do với từng mục bị bỏ qua hoặc chưa xác minh.
- **Đối chiếu lỗi baseline:** Nếu gặp lỗi trích dẫn ở `test_goal_runner.py` hoặc `test_series_context.py`, chạy lại cùng node ID trên bản trước thay đổi với cùng môi trường. Chỉ ghi nhận là lỗi có sẵn khi đã đối chiếu được và giữ ca thất bại trong báo cáo.

## Tài liệu chuyên sâu theo nhánh

Chỉ đọc tệp tham chiếu tương ứng với phạm vi đang kiểm:

- Khi thử thao tác, đối chiếu frame Figma, kiểm tra responsive, console/CSP/HTTP hoặc chẩn đoán Sakuga VFX, đọc [hướng dẫn kiểm tra giao diện](references/browser-and-vfx.md).
- Luồng cài đặt, credential, consent/stale guard, `uncertain`, Studio 5 bước / chế độ Nhanh & tương thích dự án cũ, khóa dự án, thư viện cũ, bảo mật HTTP hoặc kiểm tra tiền phát hành (wheel/CLI): đọc [references/workflows-and-release.md](references/workflows-and-release.md).

## Định dạng báo cáo QA

Giữ báo cáo ngắn gọn, bám sát bằng chứng đã quan sát:

1. Ghi phạm vi (`Focused` / `Full`), công cụ và phiên bản đã dùng. Với UI, nêu màn hình, trạng thái và kích thước viewport đã kiểm.
2. **Phát hiện (nếu có):** Với mỗi lỗi ghi rõ *Kỳ vọng vs Thực tế*, *Bước tái hiện*, *Mức ảnh hưởng*, và đường dẫn tuyệt đối tới tệp nguồn/dòng liên quan.
3. **Kết quả kiểm chứng:** Liệt kê rõ các mục *Passed*, *Failed*, *Skipped* và *Unverified* kèm lệnh đã chạy (gồm cả `.\scripts\test-web-e2e.ps1` nếu sửa web UI) và lý do cụ thể cho mọi mục bỏ qua hoặc chưa kiểm chứng.
4. **Bằng chứng trình duyệt, Figma & VFX (khi thuộc phạm vi):** Trạng thái JS console/errors/network/CSP, ảnh chụp trước/sau từ `agent-browser`, tham chiếu node Figma + ảnh đối chiếu cùng sai lệch đo được (hoặc `Unverified` kèm lý do), và bằng chứng khung hình/pixel/clip Sakuga VFX thực tế.
