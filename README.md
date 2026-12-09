# StoryAudiobook

StoryAudiobook chuyển truyện EPUB hoặc PDF (có lớp văn bản) thành sách nói tiếng Việt trên Windows qua **giao diện web Studio 4 cột nền sáng cục bộ**, tự phân vai nhân vật để đọc bằng nhiều giọng offline trên máy bạn.

Ứng dụng chỉ chạy dưới dạng web cục bộ tại `http://127.0.0.1:8765` (chỉ mở trên máy hiện tại, không mở ra mạng ngoài).

## Cài đặt lần đầu trên Windows

Để mở dự án cũ hoặc nghe lại MP3 đã tạo, bạn chỉ cần môi trường Python chạy bản web. Để tạo sách nói mới, máy cần thêm:

- **Python `>= 3.11`** bản x64 (khuyến nghị Python 3.11 hoặc 3.12; phụ thuộc runtime: `pypdf>=6.21.4,<7`).
- **FFmpeg** có bộ mã hóa `libmp3lame` nằm trong `PATH`.
- **Bộ giọng đọc offline.** Để đọc tiếng Việt, chọn **VieNeu**. Nếu máy thiếu mô hình, bấm nút cài ngay trong hộp chọn giọng. Lần cài đầu cần Internet. Sau đó Studio đọc bằng mô hình trên máy.
- **Kết nối máy chủ AI** tương thích OpenAI (Base URL, tên mô hình và khóa API nếu máy chủ yêu cầu). **Yêu cầu tương thích:** mọi yêu cầu chat — **kể cả bước `Thử kết nối AI`** — đều gửi `max_tokens: 131072`, và bước quét trước (*pre-scan*) gửi nguyên văn toàn tập (mỗi lượt phân đoạn/dịch gửi nguyên chương). Máy chủ và mô hình phải chấp nhận trần `131072` cùng dung lượng nguồn thực tế; ứng dụng **không tự chia nhỏ ngầm** khi vượt ngữ cảnh và **không tự gửi lại** các yêu cầu chưa rõ kết quả.

Trong thư mục dự án `StoryAudiobook`, tạo môi trường ảo, cài gói và khởi chạy bản web (hoặc thay `-e .` bằng đường dẫn tới tệp wheel `story_audiobook-0.1.1-py3-none-any.whl`):

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\python -m story_audiobook
```

Bạn cũng có thể chạy bằng lệnh console script hoặc tên module tương thích:

```powershell
.venv\Scripts\story-audiobook
.venv\Scripts\python -m story_audiobook.web
```

Mặc định máy chủ lắng nghe tại `http://127.0.0.1:8765` và dùng thư viện `Documents\StoryAudiobook` (tra cứu qua **Windows Known Folder**, nên tự nhận kể cả khi `Documents` nằm trên OneDrive). Có thể đổi cổng, thư mục thư viện hoặc giới hạn dung lượng tệp tải lên:

```powershell
.venv\Scripts\python -m story_audiobook --port 8765 --library "D:\DuongDan\ThuVien" --max-upload-mb 100
```

- `--port`: cổng cục bộ trên `127.0.0.1` (mặc định `8765`; nhập `0` để tự chọn cổng trống).
- `--library`: đường dẫn thư mục thư viện dự án thay cho `Documents\StoryAudiobook` (mỗi thư viện tùy chỉnh dùng cấu hình riêng, không đọc fallback từ cấu hình desktop mặc định).
- `--max-upload-mb`: giới hạn dung lượng tệp EPUB/PDF tải lên tính bằng MB (mặc định `100`, trong khoảng `1..512`).

Bấm bánh răng **Cài đặt** ở chân cột trái để mở trang cấu hình. Trang có ba thẻ **Kết nối AI**, **Giọng đọc & FFmpeg** và **Trạng thái & Token**. Nút **Quay lại Studio** đưa bạn về vị trí đang làm việc.

Trong **Kết nối AI**, nhập máy chủ và tên mô hình, bấm **Thử kết nối AI** rồi **Lưu cài đặt**. Khóa API được lưu theo địa chỉ máy chủ trong Windows Credential Manager. Mỗi dự án lưu cấu hình AI riêng trong SQLite. Bạn cũng có thể lưu cấu hình mặc định cho dự án mới vào `<library_dir>/web-settings.json`.

Trong **Giọng đọc & FFmpeg**, bạn có thể cài bộ đọc, dùng **Tự nhận diện** cho bộ đọc đã có trên máy và kiểm tra FFmpeg. Studio nạp trước tên các giọng từ danh mục cục bộ. Chọn giọng rồi bấm **Nghe thử** để phát mẫu có sẵn hoặc tạo một đoạn đọc bằng mô hình. [Mở trang giọng đọc](http://127.0.0.1:8765/#settings/tts) · [Hướng dẫn cài đặt trên Windows](HUONG_DAN_NANG_CAO.md#cai-dat-ban-dau)

### Ngôn ngữ giao diện (Tiếng Việt / English)

- Trong **trang Cài đặt** (biểu tượng bánh răng ở chân cột trái, hoặc nút **Cài đặt** trên thanh di động), chọn **Ngôn ngữ giao diện** (`Tiếng Việt` hoặc `English`) để đổi ngôn ngữ hiển thị Studio ngay lập tức mà không cần tải lại trang hay bấm **Lưu cài đặt**.
- Lựa chọn này được lưu cục bộ trên trình duyệt (`localStorage`) và **chỉ áp dụng cho giao diện Studio** — không làm thay đổi ngôn ngữ gốc của sách, bản dịch tiếng Việt, lời thoại, tên nhân vật hay dữ liệu dự án đã lưu.

### Quản lý thư viện giọng OmniVoice cục bộ

Mở **Cài đặt → Giọng đọc & FFmpeg** và chọn **OmniVoice**. Mỗi người nói cần **1–8 tệp Trung tính**, mỗi tệp dài **1–20 giây**. Tệp đầu tiên là mẫu chính. Bạn có thể thêm một tệp cho từng cảm xúc **Vui**, **Buồn**, **Giận**. Lời thoại có cảm xúc chưa thu sẽ dùng mẫu Trung tính.

- **Thêm giọng** để nhập một người nói. Đặt tên, chọn các tệp mẫu rồi xác nhận. Bạn cũng có thể mở biểu mẫu từ **Gán giọng** hoặc **Đổi giọng**.
- **Thêm nhiều giọng** để nhập nhiều người cùng lúc. Nếu mỗi người có một tệp, chọn cả `Mai.wav` và `Nam.mp3` để tạo hai giọng **Mai** và **Nam**. Nếu mỗi người có nhiều tệp, chọn thư mục cha chứa một thư mục con cho mỗi người. Xem lại tên và mẫu của từng giọng trước khi lưu. [Ví dụ cấu trúc thư mục và cách xử lý dòng lỗi](HUONG_DAN_NANG_CAO.md#them-nhieu-giong)

Chọn một giọng trong danh sách để xem các mẫu hoặc bấm **Nghe thử**. **Sửa giọng** cho phép đổi tên, đổi mẫu chính hoặc cập nhật mẫu cảm xúc. Đổi tên giữ nguyên các vai đã gán. **Xóa giọng** yêu cầu xác nhận và Studio bảo vệ những giọng đang được dự án sử dụng. VieNeu và Kokoro cũng có danh sách giọng và nút **Nghe thử**.

## Giao diện Studio 4 cột & Quy trình 5 bước

Giao diện web thống nhất toàn bộ công việc vào 4 cột nền sáng (không còn chuyển chế độ Nhanh/Chuyên nghiệp và không sửa kịch bản từng dòng):

1. **Nhập truyện cục bộ (`+ Tạo`):** Bấm nút **`+ Tạo`** ở cột trái để kéo thả hoặc chọn tệp EPUB (hoặc PDF có lớp văn bản). Bước nhập chỉ đọc tệp trên máy và chưa gửi dữ liệu tới AI. Bấm **`+`** cạnh `Tập` để thêm tập. Nhấp chuột phải vào tên dự án (nhấn giữ trên điện thoại) để **Đổi tên** hoặc **Xóa dự án**. Bấm tên chương rồi chọn **Bỏ qua chương** để loại chương khỏi lần tạo sách. Chọn **Đưa vào lại** để khôi phục.
2. **Chạy 5 bước Studio.** Bật **Tự động** rồi bấm **Bắt đầu** hoặc **Tiếp tục** ở cột phải để chạy liên tục qua 5 bước (`1. Phân tích`, `2. Dịch`, `3. Gán giọng`, `4. Tạo audio`, `5. Ghép audio`), hoặc bấm vào thanh 5 bước trên đầu khung đọc để chạy riêng từng bước và chọn chiến lược gán giọng (`AI` / `cục bộ 0 phí AI`). Lần gửi AI đầu tiên luôn hiện hộp thoại xác nhận; bước 4 và bước 5 chạy hoàn toàn cục bộ trên máy.
3. **Đọc bản dịch đồng bộ & Nghe sóng âm:** Khung giữa chỉ hiển thị thẻ câu thoại đã dịch hoàn chỉnh (chỉ xem, phân trang cửa sổ mượt cho chương dài; bước 2 có thêm chế độ đối chiếu song song chỉ đọc). Trình phát sóng âm ở đáy hỗ trợ tua trên sóng âm, **`↺15 / ▶⏸ / ↻15`**, chỉnh **`Tốc độ phát`**, bật/tắt **`Tự cuộn`** bám theo câu đang đọc, phát từng câu, chỉnh âm lượng và tải MP3 của nguồn đang nạp (từng chương hoặc tệp gộp). Cột phải hiển thị **`Giọng đọc`** với nút **`Gán giọng` / `Đổi giọng`** (bộ nhiều tập tự động đồng bộ giọng giữa các tập và chỉ gán cho nhân vật mới kể cả khi chạy lại, không cần khoá từng vai; truyện 1 tập vẫn hỗ trợ tuỳ chọn khoá giọng khi chạy lại bước 3), nút **`Nghe tệp MP3 gộp`** để phát và **`Tải tệp MP3 gộp`** để lưu bản hoàn chỉnh. Với dự án cũ chỉ có bản gộp cả bộ, các nút ghi rõ **Toàn bộ truyện** và giữ nguyên tập đang chọn.

## Nâng cấp từ bản cài cũ và mở lại sách

### Nâng cấp từ bản cài mã nguồn desktop hoặc wheel cũ (`0.1.0` → `0.1.1`)

Bản Web Studio tăng phiên bản gói lên **`0.1.1`**, đổi `story-audiobook` từ `gui-scripts` sang **console script**, bỏ phụ thuộc `PySide6` / `PySide6-Fluent-Widgets`, nâng mức tối thiểu của `pypdf` lên **`>=6.21.4,<7`**, và đóng gói tài nguyên web cục bộ cùng `THIRD_PARTY_NOTICES.md`. Chạy lệnh `pip install --upgrade` thông thường trong `.venv` hiện có (hoặc cài vào một `.venv` mới):

```powershell
# Từ mã nguồn (editable — chạy lại sau git pull để cập nhật console script và metadata):
.venv\Scripts\python -m pip install --upgrade -e .
# Hoặc từ mã nguồn (cài bản thường):
.venv\Scripts\python -m pip install --upgrade .
# Hoặc từ tệp wheel 0.1.1:
.venv\Scripts\python -m pip install --upgrade path\to\story_audiobook-0.1.1-py3-none-any.whl
```

Kiểm tra nhanh sau khi nâng cấp:

```powershell
.venv\Scripts\python -m pip check
.venv\Scripts\python -m story_audiobook --help
.venv\Scripts\story-audiobook --help
```

### Mở lại và tiếp tục sách sau khi tắt bản EXE cũ

Nếu bạn từng dùng `StoryAudiobook.exe` trước đây:

1. **Đóng hoàn toàn cửa sổ bản EXE cũ** trước khi khởi chạy bản web để nhả khóa dự án (`.project.lock`).
2. **Khởi chạy bản web** bằng `python -m story_audiobook`, `story-audiobook` hoặc `python -m story_audiobook.web`. Khi dùng thư viện mặc định (`Documents\StoryAudiobook` qua Windows Known Folder), ứng dụng tự đọc fallback cấu hình desktop cũ (qua Windows Registry) nếu chưa có `<library_dir>/web-settings.json`. Nếu `<library_dir>/web-settings.json` bị lỗi cú pháp JSON/UTF-8 hoặc thiếu mục `"settings"`, lệnh khởi chạy sẽ dừng kèm thông báo chỉ rõ đường dẫn tệp (không ghi đè tệp gốc) để bạn sửa hoặc đổi tên tạo lại.
3. **Dữ liệu và khóa API được giữ nguyên:** Lõi SQLite (`project.db`), các tập và MP3 đã tạo trong `Documents\StoryAudiobook` (kể cả OneDrive), thư mục `runtime/`, thư mục giọng `omnivoice-voices/` và khóa API trong **Windows Credential Manager** (đọc lại theo URL đã chuẩn hoá) đều tiếp tục dùng trực tiếp.
4. **Dự án từng lưu ngoài thư viện mặc định:** Danh sách mở gần đây (`projects/recent`) cũ trỏ ra ngoài thư viện **không tự nhập**. Nếu trước đây bạn lưu dự án ở thư mục khác, hãy truyền `--library "<thư-mục-cha>"` khi khởi chạy hoặc chép thư mục dự án vào `Documents\StoryAudiobook`.
5. **Không tự chạy và không cấp quyền AI ngầm:** Nếu địa chỉ máy chủ AI thay đổi, ứng dụng luôn hỏi xác nhận lại trước khi gửi truyện. Yêu cầu AI từng bị gián đoạn sau khi gửi (trạng thái chưa rõ kết quả) sẽ dừng chờ bạn xác nhận tường minh bằng mã dùng 1 lần (`retry_token`), không tự động gửi lại.

## Quyền riêng tư, bảo mật cục bộ và chi phí

- **Chỉ lắng nghe cục bộ:** Máy chủ web chỉ gắn vào `127.0.0.1`, từ chối Host/Origin ngoài máy hiện tại và bảo vệ các yêu cầu ghi bằng mã CSRF theo phiên.
- **Không cấp quyền AI ngầm:** Lần đầu gửi truyện tới một máy chủ AI, ứng dụng luôn hỏi ý bạn và hiển thị rõ máy chủ nhận cùng mô hình. Máy chủ AI nhận văn bản để phân vai và dịch, có thể tính phí.
- **Lưu trữ cục bộ:** Cấu hình web chung lưu tại `<library_dir>/web-settings.json` (không chứa API key). Khóa API lưu trong **Windows Credential Manager** theo URL chuẩn hoá, không ghi vào JSON hay thư mục dự án. Giọng đọc được tổng hợp hoàn toàn cục bộ trên máy.

## Kiểm thử E2E giao diện web

Chạy bộ kiểm thử trình duyệt thật (Chrome/Edge headless qua CDP) bằng một lệnh PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test-web-e2e.ps1 -IncludeHttpRegression
```

- **Yêu cầu:** Python trong `.venv` (có `pytest`), **Node.js `>= 22`** (dùng `WebSocket` gốc, không cần `npm install`) và **Google Chrome** hoặc **Microsoft Edge** (có thể chỉ định bằng `-ChromeBin` hoặc biến môi trường `CHROME_BIN`). Mặc định không yêu cầu FFmpeg, API key thật hay mô hình giọng đọc.
- **Phạm vi & cô lập:** Chạy trên thư mục tạm và cổng ngẫu nhiên `127.0.0.1:0`, không chạm phiên `:8765`, `Documents\StoryAudiobook`, Windows Registry hay Windows Credential Manager. Kiểm chứng giao diện 4 cột nền sáng (0 inline `<style>`, 0 lỗi CSP/console), nhập EPUB + ẩn nguyên văn khi chưa dịch + giữ dự án sau F5, trang Cài đặt 3 thẻ `<sakuga-tabs>`, thư viện giọng đọc & quản lý giọng OmniVoice cục bộ (tạo 1–8 mẫu Trung tính + cảm xúc tùy chọn, thêm nhiều giọng, xem chi tiết, sửa/xóa có bảo vệ, nghe thử), chạy thông 5 phase giả lập AI/TTS → hiện thẻ bản dịch chỉ xem & `Giọng đọc` → gán/khoá giọng, phát MP3 thật + tua + `Tốc độ phát` + `Tự cuộn` + phát/tải MP3 gộp, xoá dự án phụ an toàn, responsive `960×600`, `390×844` & `320×844`, và bộ Sakuga VFX + 9 component dùng chung.

## Tài liệu khác

- [HUONG_DAN_NANG_CAO.md](HUONG_DAN_NANG_CAO.md): cài đặt chi tiết AI/TTS/FFmpeg, nâng cấp từ bản cài/EXE cũ, quản lý nhiều tập/phiên bản, quy trình 5 bước Studio, thống kê token, log lỗi và kiểm tra mã nguồn.
- [PRODUCT.md](PRODUCT.md): phạm vi, nền tảng và các cam kết sản phẩm.
- [DESIGN.md](DESIGN.md): hệ thống thiết kế giao diện web Studio 4 cột nền sáng.
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): thông tin bản quyền, mã băm và giấy phép của các thành phần bên thứ ba đóng gói trong bản phân phối (Sakuga VFX, phông chữ Nunito và IBM Plex Mono).

## Cấu trúc mã nguồn (`src/story_audiobook`)

```text
src/story_audiobook/
├── __init__.py, __main__.py, app.py (shim tương thích trỏ về web), json_types.py
├── web/        # Máy chủ web cục bộ (127.0.0.1), CLI, cấu hình, Studio 5-phase, và tài nguyên tĩnh (assets/ + assets/components/)
├── projects/   # SQLite store, thư viện dự án, tập/lần chạy, registry, xưng hô, nhập/xuất
├── pipeline/   # Workflow 5 bước, phân tích/dịch kịch bản, chọn giọng, kiểm tra readiness
├── chat/       # ChatClient, Windows Credential Manager, thống kê token, log chẩn đoán lỗi
└── speech/     # Local TTS client, tts_worker.py độc lập, xử lý/ghép audio, sóng âm & nhịp nghỉ
```
