# Kế hoạch triển khai chế độ Nhanh cho StoryAudiobook

> **Tư liệu lịch sử (2026-12-04, lưu tại `docs/history/`):** Bản bàn giao này ghi lại kế hoạch chế độ Nhanh của ứng dụng desktop PySide6/Fluent Widgets cũ trước khi dự án chuyển sang Web Studio 4 cột nền sáng (FastAPI + React 19). Nội dung gốc được giữ nguyên để tham khảo lịch sử; xem tài liệu hiện hành tại [README.md](../../README.md), [PRODUCT.md](../../PRODUCT.md) và [DESIGN.md](../../DESIGN.md).

**Người triển khai:** Antigravity. **Nền tảng:** ứng dụng Windows hiện có, PySide6 và Fluent Widgets. **Người dùng chính:** người biết mở một tệp EPUB và bấm nghe, ít quen cài đặt phần mềm.

**Trải nghiệm cần bàn giao:** người dùng thả EPUB hoặc chọn tệp, bấm **Tạo sách nói**, rồi bấm **Nghe chương…** ngay khi có chương sẵn sàng. Trên máy đã thiết lập và dự án đã cấp quyền, chỉ cần một quyết định sau khi chọn tệp để chạy đến MP3. Tính riêng thao tác chọn file trong Windows, thiết lập lần đầu và đồng ý gửi nội dung. Người dùng không phải đặt tên dự án, chia chương, gán giọng, duyệt bản dịch hoặc chọn thư mục xuất để nghe.

## Điểm xuất phát

- Làm trên trạng thái làm việc hiện tại. Nhiều thay đổi và tệp mới chưa commit, gồm trình phát, hộp cài đặt và các test luồng Nhanh. Xem diff trước khi sửa, giữ các thay đổi đang có.
- Xem ảnh thật trong [ui-captures/](../../ui-captures/): 01 (thư viện), 39 và 39b (Nhanh), 11 và 14 (chọn chương và nghe), 15 và 16 (thiết lập). Đọc [PRODUCT.md](../../PRODUCT.md), [DESIGN.md](../../DESIGN.md), [AGENTS.md](../../AGENTS.md) và [.impeccable/critique/2026-12-04T08-45-54Z__ui-captures.md](../../.impeccable/critique/2026-12-04T08-45-54Z__ui-captures.md). Bộ ảnh là một dự án có sẵn. Không suy ra trải nghiệm máy mới hoặc chất lượng giọng từ ảnh.
- App đã nhập EPUB/PDF, đặt tên theo tệp, tự chạy qua các bước đã kiểm tra, phân vai, dịch, xuất MP3 và phát trong app. Dùng lại `app.py`, `workflow.py`, `store.py`, `audio_player.py` trong `src/story_audiobook/` và các test đi kèm. Đây là thay đổi trải nghiệm quanh luồng xử lý hiện có.

## Công việc và thứ tự triển khai

| Mốc | Đầu việc | Phụ thuộc | Khi nào nghiệm thu được |
| --- | --- | --- | --- |
| 1 | Thư viện và trang Nhanh sau khi nhập | Làm trước | Thả EPUB → thấy đúng sách và một nút **Tạo sách nói**, chưa gửi nội dung |
| 2 | Nối trang Nhanh với tiến độ, quyền gửi và tiếp tục | Sau 1 | Một lần bắt đầu chạy đến MP3, dừng và tiếp tục đúng trạng thái |
| 3 | Chọn chương, nghe chương sớm, tìm MP3 | Sau 2 | Nghe đúng chương đã xong khi chương kế tiếp còn đang tạo |
| 4 | Thiết lập trên máy mới | Có thể chuẩn bị song song với 1, nối vào 2 | Tìm được cấu hình có sẵn, thiếu gì hướng dẫn đúng việc đó, quay lại đúng cuốn sách |
| 5 | Nghe mẫu nhiều vai, đổi riêng giọng, nghe tiếp | Sau 3 | Dùng được như tùy chọn, không thêm bước bắt buộc vào luồng chính |
| 6 | Kiểm thử Windows và bàn giao kết quả | Theo từng mốc và cuối đợt | Có kết quả kiểm tra, ảnh của giao diện chạy thật và danh sách phần còn chưa kiểm chứng |

### 1. Đưa người mới từ thư viện tới đúng màn hình

- Giữ nguồn nhập chung cho nút chọn và kéo thả, hỗ trợ cả EPUB lẫn PDF như hiện tại. Đặt hành động chọn sách ở vị trí nổi bật. Dùng một câu mô tả kết quả: “Ứng dụng tự chọn giọng cho người kể và các nhân vật.” Đưa tạo bộ trống, chọn chế độ biên tập và cài đặt chi tiết xuống nhóm phụ.
- Dự án mới mặc định Nhanh. Sau khi nhập thành công, mở trang Nhanh gồm tên sách, ngôn ngữ đọc thực tế, số chương sẽ tạo và **Tạo sách nói**. Dùng cùng nhãn ở nút và lời hướng dẫn. Trạng thái tệp lỗi phải cho chọn lại; không tự gọi AI khi nhập.
- Nút phụ **Tùy chỉnh giọng và bản dịch** mở studio sẵn có. Có lối quay lại Nhanh, giữ tập, chương, bản đọc và sửa đổi đã lưu. Ẩn bảng đoạn, danh mục giọng, phiên bản và các thẻ duyệt khỏi trang Nhanh. Dự án cũ tiếp tục dùng chế độ đã lưu; dự án cũ chưa có lựa chọn vẫn mở theo mặc định cũ.
- Bắt đầu tại `app.py` với `_import_book`, `import_epub`, `_change_conversion_mode`, `_update_controls`. Kiểm tra cả cách mở lại sách từ thư viện và thêm tập vào bộ đang có.

### 2. Hiện một hành động chính phù hợp với từng trạng thái

| Trạng thái thật | Người đọc thấy hoặc có thể làm |
| --- | --- |
| Sẵn sàng | Tên sách, tiếng đọc, số chương được chọn, **Tạo sách nói** |
| Thiếu thiết lập | Tên thành phần thiếu và một hành động khắc phục ở mốc 4; vẫn mở được sách hoặc nghe MP3 hiện có |
| Cần quyền gửi | Nói ngắn gọn nội dung nào sẽ gửi, gửi đến đâu và có thể tính phí. Dùng cơ chế cấp quyền hiện tại theo dự án và máy chủ |
| Đang xử lý | Ví dụ “Đang chọn giọng cho nhân vật” hoặc “Đã tạo 3/12 chương”. Hiện **Tạm dừng** khi tác vụ hỗ trợ, và nút nghe khi có chương dùng được |
| Tạm dừng / đóng rồi mở | **Tiếp tục tạo sách nói** từ kết quả đã lưu. Mở app không tự tiếp tục |
| Yêu cầu trước chưa rõ kết quả | Nêu lý do, khả năng tính phí nếu gửi lại và yêu cầu xác nhận riêng |
| Có audio / hoàn tất | **Nghe [tên chương]** hoặc **Nghe tiếp** nếu có vị trí thật, kèm thao tác phụ **Mở thư mục MP3** |

- Dùng trạng thái hiện tại của workflow, các chương đã chọn và kết quả đã ghi thành công. Thống nhất số chương giữa tiến độ và trình phát; tách chương trống/bỏ qua. Nếu bản dịch đã xong nhưng còn điều kiện duyệt, gọi đúng tên điều kiện. Không suy thời gian còn lại từ số chương nếu chưa có dữ liệu.
- Giữ các điều kiện kiểm tra trước khi tự chuyển bước, cả ở luồng sửa lỗi. Hủy xác nhận phải trở về sách vừa chọn. Bấm hai lần không tạo hai lượt xử lý. Kiểm tra `_require_consent`, `_run_header_action`, `_after_phase`, `workflow.phase_state` và `tests/test_studio_flow.py`.

### 3. Cho nghe đúng chương ngay khi có thành phẩm

- Dùng cùng mã chương cho danh sách và trình phát. Giữ đúng tập, phiên bản dự án, bản đọc và lựa chọn của người dùng khi danh sách cập nhật. Không dùng số thứ tự dòng làm danh tính chương.
- Chương mặc định để nghe là chương đã xong trong phạm vi đang mở. Chỉ giới thiệu MP3 khi tệp đã ghi xong, tồn tại và còn khớp với nội dung/giọng hiện hành. Bản cũ vẫn có thể truy cập với nhãn rõ trong công cụ chi tiết.
- Đọc các kết quả đã ghi trong khi worker tiếp tục. Cho người dùng bấm phát chương 1 trong lúc chương 2 đang được tạo; không tự phát, đổi chương hoặc cắt ngang âm thanh khi có tệp mới. **Mở thư mục MP3** phải mở đúng nơi chứa bản đang nghe.
- Điểm ghép: `_select_chapter`, `_refresh_exports`, `_listen_to_volume`, `_play_selected_audio`, `_refresh_committed`, `Project.audio_current`, `Project.audio_playback_path`. Rà các điều kiện `_busy()` đang chặn cả đọc và thao tác thay đổi dữ liệu.

### 4. Giúp thiết lập lần đầu mà không cần biết đường dẫn kỹ thuật

- Phân biệt **đã tìm thấy cấu hình**, **đã kiểm tra hoạt động** và **còn thiếu** cho kết nối AI, bộ giọng tiếng Việt và FFmpeg có bộ mã hóa MP3. Tái sử dụng kiểm tra trong `_update_readiness`, `SettingsDialog._installed_tts`, `_probe_chat`, `_probe_tts` và bước kiểm tra render sẵn có. Chạy kiểm tra nặng ngoài luồng giao diện; thử kết nối không gửi nội dung truyện.
- Ưu tiên cấu hình đang có của người dùng. Với máy mới, tìm bộ giọng tiếng Việt tương thích đang cài; cho phép chọn **một thư mục bộ giọng** để app nhận diện các thành phần và thử đọc. Nếu còn thiếu, chỉ rõ việc cần làm và cung cấp hướng dẫn thực sự sử dụng được. Cho truy cập cấu hình máy chủ, mô hình, thiết bị và đường dẫn trong phần nâng cao. Sau khi sửa, kiểm tra lại rồi quay về đúng sách.
- Bản EXE hiện không đóng gói model. Kiểm tra tài liệu/đóng gói để chọn con đường cho máy trắng: nếu có gói phân phối hợp lệ, thực hiện đầy đủ tải/cài, kiểm tra phiên bản và tính toàn vẹn, thử đọc, xử lý hủy hoặc gián đoạn. Nếu repo chưa cung cấp nguồn gói như vậy, triển khai ngay đường nhận bộ giọng đã chuẩn bị cùng hướng dẫn lấy/chuẩn bị bộ giọng theo phương thức hiện được hỗ trợ. Ghi riêng phần còn cần cho trải nghiệm cài một nút; không hiển thị nút cài khi chưa có gói hoạt động.
- Nghiệm thu riêng ba tình huống: máy đã sẵn sàng, máy thiếu đúng một phụ thuộc và hồ sơ Windows sạch chưa có bộ giọng. Ở tình huống cuối, phân biệt phần đã thử trên hồ sơ sạch với thử bằng fixture giả lập.

### 5. Thể hiện lợi ích nhiều nhân vật qua âm thanh

- **Nghe thử hội thoại** là tùy chọn khi có dữ liệu thực. Chọn một đoạn ngắn từ cuốn sách đang mở có ít nhất hai vai khác nhau, ưu tiên đoạn có cả lời kể và hội thoại. Dùng audio hoặc đoạn âm thanh đã hoàn tất có thể xác định đúng vị trí, hoặc tác vụ nghe thử riêng khi worker rảnh. Không gọi AI thêm hay viết đè MP3 chính chỉ vì người dùng bấm nghe thử. Nếu chưa có hội thoại phù hợp, cho nghe chương hiện có.
- Từ mẫu nghe mở **Đổi giọng** cho đúng vai. Dùng chức năng lưu phân vai đã có; giữ các vai khác, đánh dấu đúng những chương bị ảnh hưởng và cho người dùng chủ động tạo lại. Không buộc nghe mẫu hay duyệt giọng mới được tạo sách.
- **Nghe tiếp** khôi phục đúng chương/vị trí sau khi đóng mở app. Lưu theo dự án, phiên bản, bản đọc, chương và định danh tệp; tránh ghi mỗi lần con trỏ chạy. Nghe mẫu không thay mốc nghe sách. Khi tệp bị thay/xóa, chọn lại hành động phát hợp lệ.

### 6. Kiểm tra và bằng chứng bàn giao

1. Mở một EPUB trong thư mục dữ liệu thử. Kiểm tra kéo thả và nút chọn tệp, số lần phải quyết định, có thể chạy toàn bộ qua một lần bấm bắt đầu trên cấu hình đã cấp quyền. MP3 sinh ra phải mở được trong trình phát. Kiểm tra nhánh từ chối cấp quyền, lỗi kết nối, bấm bắt đầu hai lần và yêu cầu chưa rõ kết quả.
2. Giữ worker đang xử lý chương 2 rồi phát chương 1. Kiểm tra bài có chương trống/bỏ qua, hai tập cùng số chương, đổi bản đọc, MP3 thiếu/cũ; trạng thái và tệp phát phải luôn khớp. Thử tạm dừng, đóng/mở và tiếp tục tạo. Kiểm tra mốc nghe độc lập với mốc xử lý.
3. Mở dự án Biên tập cũ, sửa một đoạn hoặc một giọng, chuyển qua lại Nhanh, xác minh dữ liệu vẫn còn. Thử bộ giọng có một vai và nhiều vai; khi có mẫu nhiều vai thì xác minh đúng giọng theo kịch bản. Thử ở kích thước cửa sổ desktop và compact, thao tác chính bằng bàn phím.
4. Dùng dữ liệu tạm và dịch vụ giả/loopback trong kiểm thử tự động. Tận dụng các suite `test_studio_flow`, `test_studio_ui`, `test_live_browse`, `test_audio_player`, `test_audio_exports`, `test_tts_settings`, `test_workflow`; thêm test cho hồi quy mà các suite hiện tại chưa bao phủ. Theo `AGENTS.md`, chạy **pyright trên từng file Python đã sửa** (hoặc **ruff check** cho các file đó), xử lý lỗi mới trước khi bàn giao.
5. Bàn giao danh sách thay đổi theo mốc, lệnh và kết quả đã chạy, ảnh trang sẵn sàng/đang tạo/có chương nghe được/thiếu cấu hình, cùng phần cần thử trên máy sạch hoặc với giọng thật. Phân biệt kết quả chạy từ mã nguồn với bản EXE đã kiểm tra. Không thử bằng cách thay cấu hình thật hoặc gửi sách cá nhân đến dịch vụ trả phí.
6. Sau khi có bản dùng thử, giao 5 người mới một EPUB và yêu cầu “Hãy nghe một đoạn có hai nhân vật nói chuyện”. Chủ sản phẩm tổ chức lượt thử này; mục tiêu là ít nhất 4/5 tự làm được trên máy đã thiết lập, không cần mở Cài đặt hoặc Phân vai. Ghi nhận nơi họ dừng và họ có nghe ra hai vai không. Báo cáo kết quả khi có người dùng thực tế.
