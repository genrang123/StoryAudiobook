- Luôn dùng Pi GPT-6.2 Astra (`gpt-6.2-astra`) với `reasoningEffort=ultra` để phân tích và lập kế hoạch.
- Luôn giao phần triển khai cho Antigravity Gemini 4 Neon (`gemini-4-neon`) với `thought_level=high`.
- Khi cập nhật giao diện web StoryAudiobook, luôn sử dụng [skill `story-audiobook-qa`](.agents/skills/story-audiobook-qa/SKILL.md), chạy `.\scripts\test-web-e2e.ps1` từ thư mục gốc repo sau khi thay đổi và báo cáo đầy đủ kết quả (gồm cả các kiểm tra bị bỏ qua hoặc chưa chạy).

Sau khi chỉnh sửa bất kỳ file Python nào, luôn kiểm tra lỗi bằng `pyright <file>` (hoặc `ruff check <file>`) và xử lý hết các lỗi mới phát sinh trước khi kết thúc.
