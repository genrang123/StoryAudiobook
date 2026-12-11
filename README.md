# StoryAudiobook

StoryAudiobook chuyển truyện EPUB hoặc PDF (có lớp văn bản) từ nhiều ngôn ngữ nguồn sang sách nói theo **14 bản ngôn ngữ đích**: **Tiếng Việt (`vi`, mặc định)**, **Tiếng Anh (Mỹ) (`en`)**, **Quan thoại (Giản thể) (`zh`)**, **Tiếng Nhật (`ja`)**, **Tiếng Hàn (`ko`)**, **Tiếng Pháp (`fr`)**, **Tiếng Đức (`de`)**, **Tiếng Tây Ban Nha (`es`)**, **Tiếng Ý (`it`)**, **Tiếng Bồ Đào Nha (`pt`)**, **Tiếng Nga (`ru`)**, **Tiếng Hindi (`hi`)**, **Tiếng Thái (`th`)** và **Tiếng Indonesia (`id`)** trên Windows qua **giao diện web Studio 4 cột nền sáng cục bộ**, hỗ trợ cả **dịch trực tiếp giữa nhiều cặp ngôn ngữ** (không cần qua tiếng Anh trung gian) lẫn **đọc nguyên tác** nhiều giọng offline trên máy bạn.

Ứng dụng chỉ chạy dưới dạng web cục bộ tại `http://127.0.0.1:8765` (chỉ mở trên máy hiện tại, không mở ra mạng ngoài).

**Điều hướng nhanh:** [Chạy FastAPI Studio](#cai-dat-va-chay) · [Build frontend](#build-frontend) · [Kiểm thử](#kiem-thu) · [Hướng dẫn nâng cao](docs/HUONG_DAN_NANG_CAO.md) · [Đánh giá phát hành](docs/RELEASE_READINESS.md) · [Sản phẩm](PRODUCT.md) · [Thiết kế](DESIGN.md)

### Đọc và nghe trong Studio

![Studio mở truyện Trạm đèn ven biển với danh sách ba chương, nội dung chương đầu, sóng âm và nút tải MP3 gộp.](docs/images/studio-doc-va-nghe.webp)

Trong truyện minh họa *Trạm đèn ven biển*, chọn một chương ở cột trái để đọc hoặc nghe. Thanh sóng âm phía dưới cho phép tua đến đoạn muốn nghe lại. Khi cả tập đã hoàn thành, nút **Tải MP3 gộp** nằm ở cột phải.

<a id="cai-dat-va-chay"></a>
## Cài đặt lần đầu trên Windows

Để mở dự án cũ hoặc nghe lại MP3 đã tạo, bạn chỉ cần môi trường Python chạy bản web. Để tạo sách nói mới, máy cần thêm:

- **Python `>= 3.11`** bản x64 (khuyến nghị Python 3.11 hoặc 3.12; phụ thuộc runtime: `fastapi>=0.115,<1`, `uvicorn>=0.32,<1`, `pypdf>=6.21.4,<7`). Gói Python đã cài đặt phục vụ sẵn tài nguyên giao diện React 19 / Tailwind CSS dựng trước hoàn toàn offline và **không cần Node.js** khi chạy.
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

Trong **Giọng đọc & FFmpeg**, bạn có thể cài bộ đọc, dùng **Tự nhận diện** cho bộ đọc đã có trên máy và kiểm tra FFmpeg. Studio nạp trước tên các giọng từ danh mục cục bộ. Chọn giọng rồi bấm **Nghe thử** để phát mẫu có sẵn hoặc tạo một đoạn đọc bằng mô hình. [Mở trang giọng đọc](http://127.0.0.1:8765/#settings/tts) · [Hướng dẫn cài đặt trên Windows](docs/HUONG_DAN_NANG_CAO.md#cai-dat-ban-dau)

### Ngôn ngữ giao diện (Tiếng Việt / English)

- Trong **trang Cài đặt** (biểu tượng bánh răng ở chân cột trái, hoặc nút **Cài đặt** trên thanh di động), chọn **Ngôn ngữ giao diện** (`Tiếng Việt` hoặc `English`) để đổi ngôn ngữ hiển thị Studio ngay lập tức mà không cần tải lại trang hay bấm **Lưu cài đặt**.
- Lựa chọn này được lưu cục bộ trên trình duyệt (`localStorage`) và **chỉ áp dụng cho giao diện Studio** — không làm thay đổi ngôn ngữ gốc của sách, bản dịch tiếng Việt, lời thoại, tên nhân vật hay dữ liệu dự án đã lưu.

### Quản lý thư viện giọng OmniVoice cục bộ

Mở **Cài đặt → Giọng đọc & FFmpeg** và chọn **OmniVoice**. Mỗi người nói cần **1–8 tệp Trung tính**, mỗi tệp dài **1–20 giây**. Tệp đầu tiên là mẫu chính. Bạn có thể thêm một tệp cho từng cảm xúc **Vui**, **Buồn**, **Giận**. Lời thoại có cảm xúc chưa thu sẽ dùng mẫu Trung tính.

- **Thêm giọng** để nhập một người nói. Đặt tên, chọn các tệp mẫu và ít nhất một **Ngôn ngữ hỗ trợ** rồi xác nhận. Có thể chọn nhiều ngôn ngữ trong 14 bản đích (`vi`, `en`, `zh`, `ja`, `ko`, `fr`, `de`, `es`, `it`, `pt`, `ru`, `hi`, `th`, `id`) cho cùng người nói. Bạn cũng có thể mở biểu mẫu từ **Gán giọng** hoặc **Đổi giọng**.
- **Thêm nhiều giọng** để nhập nhiều người cùng lúc. Nếu mỗi người có một tệp, chọn cả `Mai.wav` và `Nam.mp3` để tạo hai giọng **Mai** và **Nam**. Nếu mỗi người có nhiều tệp, chọn thư mục cha chứa một thư mục con cho mỗi người. Xem lại tên, mẫu và chọn ngôn ngữ hỗ trợ riêng cho từng giọng trước khi lưu. [Ví dụ cấu trúc thư mục và cách xử lý dòng lỗi](docs/HUONG_DAN_NANG_CAO.md#them-nhieu-giong)

**Ngôn ngữ hỗ trợ** là khai báo của bạn về những ngôn ngữ muốn dùng để nhân bản giọng; ứng dụng không tự kiểm chứng chất lượng phát âm. Các thẻ này quyết định giọng có xuất hiện cho **bản ngôn ngữ đích** đang chọn hay không, độc lập với ngôn ngữ của mẫu tham chiếu. Một người nói giữ cùng ID và các mẫu cảm xúc khi dùng cho nhiều bản đích. Trong **Sửa giọng**, bạn có thể chỉ đổi các thẻ ngôn ngữ mà không tải lại mẫu; bỏ một thẻ sẽ làm giọng không còn phù hợp với bản đích đó, kể cả ngôn ngữ đã lưu trước đây.

![Hộp Thêm giọng OmniVoice với giọng Mai Anh được gắn thẻ tiếng Việt, tiếng Anh và tiếng Pháp, cùng một mẫu thu trung tính.](docs/images/giong-omnivoice.webp)

Giọng cũ chỉ có trường `language` và chưa có `supported_languages` tiếp tục dùng cho ngôn ngữ đã lưu, kể cả mã vùng tương thích như `en-US` cho bản `en`. Mở **Sửa giọng** để khai báo thêm ngôn ngữ, không cần chỉnh `voice.json` thủ công. Nếu từng tự đổi trường `language` của giọng cũ, giá trị đó vẫn chỉ cho phép một ngôn ngữ khi chưa có mảng thẻ; một mảng `supported_languages` đã lưu sẽ quyết định các bản đích được phép dùng giọng. Nếu một bản đích chưa có giọng được gắn thẻ phù hợp, hãy thêm giọng hoặc sửa các thẻ của giọng hiện có trước khi gán và tạo audio; Studio không tự chọn một giọng khác ngôn ngữ.

Chọn một giọng trong danh sách để xem các mẫu hoặc bấm **Nghe thử**. **Sửa giọng** cho phép đổi tên, đổi mẫu chính hoặc cập nhật mẫu cảm xúc. Đổi tên giữ nguyên các vai đã gán. **Xóa giọng** yêu cầu xác nhận và Studio bảo vệ những giọng đang được dự án sử dụng. **VieNeu** (`vi`), **Kokoro ONNX** (`en`, `zh`), **eSpeak NG 1.52.0** (chạy cục bộ hoàn toàn trên CPU cho 13 bản ngôn ngữ `en`, `zh`, `ja`, `ko`, `fr`, `de`, `es`, `it`, `pt`, `ru`, `hi`, `th`, `id`; với tiếng Nhật, văn bản trong khung đọc và tệp xuất vẫn giữ kanji nguyên bản, chỉ chuyển tự động kanji → kana cục bộ khi eSpeak NG tổng hợp âm thanh) và **Supertonic 3** (chạy cục bộ trên CPU **chỉ cho tiếng Anh**, không hỗ trợ các ngôn ngữ khác; tuân theo [giấy phép OpenRAIL](https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE) của nhà phát hành mô hình, bao gồm yêu cầu công bố âm thanh do máy tạo theo mục (e)) cũng có danh sách giọng và nút **Nghe thử**. Studio luôn lọc giọng đúng ngôn ngữ bản đích và **không tự thay thế bằng giọng của ngôn ngữ khác** khi thiếu giọng tương thích.

## Giao diện Studio 4 cột & Quy trình 5 bước

Giao diện web thống nhất toàn bộ công việc vào 4 cột nền sáng:

1. **Nhập truyện cục bộ (`+ Tạo`):** Bấm nút **`+ Tạo`** ở cột trái để kéo thả hoặc chọn tệp EPUB (hoặc PDF có lớp văn bản). Bước nhập chỉ đọc tệp trên máy và chưa gửi dữ liệu tới AI. Bấm **`+`** cạnh `Tập` để thêm tập. Nhấp chuột phải vào tên dự án (nhấn giữ trên điện thoại) để **Đổi tên** hoặc **Xóa dự án**. Bấm tên chương rồi chọn **Bỏ qua chương** để loại chương khỏi lần tạo sách. Chọn **Đưa vào lại** để khôi phục.
2. **Phân biệt ngôn ngữ gốc của tập và 14 bản ngôn ngữ đích:**
   - **Ngôn ngữ gốc của tập (đầu vào):** Là ngôn ngữ viết của tệp EPUB/PDF nhập vào. EPUB có thẻ `<dc:language>` hợp lệ sẽ được tự nhận diện theo từng tập; với PDF hoặc EPUB chưa rõ ngôn ngữ gốc, bạn chọn và bấm **Xác nhận ngôn ngữ gốc** một lần trước khi chạy. Ngôn ngữ gốc chấp nhận **mọi mã BCP47 hợp lệ** (ví dụ `ja`, `fr`, `th`, `ar`, `pt-BR`, `en-GB`, `zh-Hant`), không bị giới hạn trong 14 bản đích.
   - **14 bản ngôn ngữ đích (đầu ra):** Chọn trong hộp **Bản ngôn ngữ** trên đầu khung đọc (`vi`, `en`, `zh`, `ja`, `ko`, `fr`, `de`, `es`, `it`, `pt`, `ru`, `hi`, `th`, `id`; mặc định `vi`). Studio dịch trực tiếp từ ngôn ngữ gốc của tập sang bản đích đã chọn **mà không cần tiếng Anh làm trung gian** (ví dụ nguyên tác tiếng Nhật → tiếng Pháp, tiếng Pháp → tiếng Hàn, tiếng Thái → tiếng Indonesia). Khi ngôn ngữ gốc của tập trùng bản đích, Studio tự bật **Đọc nguyên tác** (giữ nguyên chính tả/chữ viết gốc và bỏ qua bước dịch). Mỗi lượt bấm **Bắt đầu** chỉ sản xuất bản ngôn ngữ đang chọn; chuyển qua lại giữa các bản để đọc và nghe hoàn toàn **không gọi AI**.
   - **Cấu hình bộ đọc cục bộ theo bản & không thay thế chéo ngôn ngữ:** Mỗi bản ngôn ngữ có thể để **Tự động** (theo Cài đặt) hoặc chọn **Bộ đọc bản này** ngay trong khu vực **Giọng đọc** (cột phải và bước 3) mà không ảnh hưởng MP3 của các bản ngôn ngữ khác. Với 11 bản mới (`ja`, `ko`, `fr`, `de`, `es`, `it`, `pt`, `ru`, `hi`, `th`, `id`) cũng như `en` và `zh`, bạn có thể cài/chọn **eSpeak NG 1.52.0** (CPU ngoại tuyến, sẵn từ điển và dữ liệu phát âm cho cả 13 ngôn ngữ) hoặc dùng **OmniVoice** khi đã có mô hình cục bộ và giọng mẫu gắn đúng ngôn ngữ đích trong `omnivoice-voices/`. Studio **không bao giờ tự thay thế bằng giọng khác ngôn ngữ** khi thiếu giọng tương thích. Bạn cũng có thể chọn **Dùng một giọng cho cả cuốn**, nghe thử đoạn thoại rồi xác nhận trước khi ghi đè các vai đã gán. Việc sử dụng đầu ra âm thanh của các mô hình/giọng bên thứ ba tuân theo điều khoản giấy phép riêng của từng mô hình (ví dụ: **Supertonic 3** chỉ hỗ trợ tiếng Anh và yêu cầu công bố rõ bản đọc do máy tạo theo [OpenRAIL mục (e)](https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE)).
3. **Kết nối AI, xác nhận quyền gửi và chạy trọn 5 bước tới tải MP3:** Cấu hình máy chủ chat tương thích OpenAI của riêng bạn trong **Cài đặt → Kết nối AI** (không tự gọi mô hình bên ngoài). Bật **Tự động** rồi bấm **Bắt đầu** hoặc **Tiếp tục** ở cột phải để chạy liên tục qua 5 bước (`1. Phân tích`, `2. Dịch`, `3. Gán giọng`, `4. Tạo audio`, `5. Ghép audio`), hoặc bấm vào thanh 5 bước trên đầu khung đọc để chạy riêng từng bước. Lần gửi AI đầu tiên luôn hiện hộp thoại xác nhận ghi rõ **bản ngôn ngữ đích**, chế độ (**Dịch** hay **Đọc nguyên tác**), địa chỉ máy chủ và mô hình; bước 1 được tái sử dụng giữa các bản ngôn ngữ cùng tập, còn bước 4 và bước 5 chạy hoàn toàn cục bộ trên máy rồi tạo các liên kết nghe/tải MP3 gắn rõ từng bản ngôn ngữ.
4. **Đọc, sửa từng câu & Nghe sóng âm:** Khung giữa hiển thị thẻ câu thoại đã sẵn sàng (phân trang cửa sổ mượt cho chương dài; bước 2 hỗ trợ đối chiếu song song **Bản gốc** vs **Bản dịch** / **Bản đọc**). Bạn có thể bấm **Sửa câu** ngay trên từng câu, bấm **Nghe câu đã sửa** / **Nghe thử câu** để nghe đúng câu vừa chỉnh, và xử lý các câu đánh dấu **Cần xem lại** (**Giữ bản sửa** hoặc **Nhận bản dịch mới**) khi nguyên tác thay đổi. Trình phát sóng âm ở đáy hỗ trợ tua trên sóng âm, **`↺15 / ▶⏸ / ↻15`**, **`Tốc độ phát`**, **`Tự cuộn`**, phát từng câu, chỉnh âm lượng và tải MP3 gắn rõ từng bản ngôn ngữ. Khi sửa câu hoặc đổi giọng sau khi đã xuất, Studio giữ lại bản cũ dưới nhãn **Bản xuất trước** để đối chiếu và đánh dấu **Cần tạo lại** cho tới khi bạn tạo và ghép lại MP3 mới. Cột phải hiển thị **`Giọng đọc`** với nút **`Gán giọng` / `Đổi giọng`** và các nút nghe/tải MP3 gộp theo từng bản ngôn ngữ. Với dự án cũ chỉ có bản gộp cả bộ, các nút ghi rõ **Toàn bộ truyện** và giữ nguyên tập đang chọn.

### Đối chiếu và sửa bản dịch

Ở bước **Dịch**, Studio đặt từng đoạn nguyên tác cạnh bản dịch của ấn bản đang chọn. Trong ví dụ dưới đây, bản gốc tiếng Việt nằm bên trái và bản tiếng Anh nằm bên phải. Chọn **Sửa câu** để chỉnh lời văn hoặc **Nghe thử câu** để kiểm tra cách đọc.

![Bước Dịch hiển thị ba đoạn của chương Lá thư trong chai với nguyên tác tiếng Việt và bản dịch tiếng Anh song song.](docs/images/doi-chieu-ban-dich.webp)

## Nâng cấp từ bản cài cũ và mở lại sách

### Nâng cấp từ bản cài mã nguồn desktop hoặc wheel cũ (`0.1.0` → `0.1.1`)

Bản Web Studio tăng phiên bản gói lên **`0.1.1`**, đổi `story-audiobook` từ `gui-scripts` sang **console script**, bỏ phụ thuộc `PySide6` / `PySide6-Fluent-Widgets`, chuyển máy chủ web cục bộ sang **`fastapi>=0.115,<1`** + **`uvicorn>=0.32,<1`**, nâng mức tối thiểu của `pypdf` lên **`>=6.21.4,<7`**, và đóng gói tài nguyên web React/Tailwind dựng sẵn cục bộ (chạy offline không cần Node.js) cùng `THIRD_PARTY_NOTICES.md`. Chạy lệnh `pip install --upgrade` thông thường trong `.venv` hiện có (hoặc cài vào một `.venv` mới):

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

<a id="build-frontend"></a>
## Phát triển giao diện web (React & Tailwind)

Mã giao diện nằm trong `frontend/src/`. Khi cài wheel, FastAPI phục vụ sẵn HTML, CSS, phông chữ và gói React tại `/assets/studio-react.js`. Người dùng chỉ cần Python để mở Studio.

Để phát triển giao diện, dùng Node.js 22 trở lên. Chạy hai lệnh sau từ thư mục gốc.

```powershell
npm ci
npm run build
```

Repo dùng một `package-lock.json` chung. Sau khi cài phụ thuộc, `npm run build` chạy được cả ở thư mục gốc và trong `frontend/`. Lệnh này dựng trang HTML từ cùng cây React dùng trên trình duyệt và ghi tài nguyên vào `src/story_audiobook/web/static/`. Khi sửa giao diện, chỉnh CSS nguồn trong `frontend/src/styles/`. Dùng `npm run build:css` để dựng riêng CSS và `npm run check:theme` để so CSS đã đóng gói với nguồn.

<a id="kiem-thu"></a>
## Kiểm thử (Unit, Static & E2E giao diện web)

Chạy kiểm thử lõi Python, kiểm tra tĩnh và kiểm thử trình duyệt thật (Chrome/Edge headless qua CDP) từ thư mục gốc dự án:

```powershell
# Kiểm thử đơn vị / hồi quy và kiểm tra tĩnh:
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check src tests
.venv\Scripts\python -m mypy src
.venv\Scripts\python -m pyright --pythonpath .venv\Scripts\python.exe src

# Kiểm thử E2E giao diện web + hồi quy HTTP:
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test-web-e2e.ps1 -IncludeHttpRegression
```

- **Yêu cầu (chỉ trên máy phát triển/kiểm thử):** Python trong `.venv` (có `pytest`, `fastapi`, `uvicorn`), **Node.js `>= 22`** cùng `npm ci` tại thư mục gốc dự án (cung cấp `esbuild` cục bộ trong `node_modules/` để kiểm tra cú pháp các module React/ESM trong `frontend/src/` và chạy fixture `esbuild` phục vụ kiểm thử, đồng thời dùng `node --check` cho gói dựng sẵn / tài nguyên Sakuga / script E2E và `WebSocket` gốc cho CDP; **không bao giờ cần Node.js hay `npm` khi cài đặt hoặc khởi chạy gói Python wheel**) và **Google Chrome** hoặc **Microsoft Edge** (có thể chỉ định bằng `-ChromeBin` hoặc biến môi trường `CHROME_BIN`). Mặc định không yêu cầu FFmpeg, API key thật hay mô hình giọng đọc.
- **Phạm vi & cô lập:** Chạy trên thư mục tạm và cổng ngẫu nhiên `127.0.0.1:0`, không chạm phiên `:8765`, `Documents\StoryAudiobook`, Windows Registry hay Windows Credential Manager. Kiểm chứng giao diện 4 cột nền sáng (0 inline `<style>`, 0 lỗi CSP/console), nhập EPUB + ẩn nguyên văn khi chưa dịch + giữ dự án sau F5, trang Cài đặt 3 thẻ `<sakuga-tabs>`, thư viện giọng đọc & quản lý giọng OmniVoice cục bộ (tạo 1–8 mẫu Trung tính + cảm xúc tùy chọn, thêm nhiều giọng, xem chi tiết, sửa/xóa có bảo vệ, nghe thử), chạy thông 5 phase giả lập AI/TTS → hiện thẻ bản dịch chỉ xem & `Giọng đọc` → gán/khoá giọng, phát MP3 thật + tua + `Tốc độ phát` + `Tự cuộn` + phát/tải MP3 gộp, xoá dự án phụ an toàn, responsive `960×600`, `390×844` & `320×844`, và bộ Sakuga VFX + 9 component dùng chung.

## Tài liệu khác

- [docs/HUONG_DAN_NANG_CAO.md](docs/HUONG_DAN_NANG_CAO.md): cài đặt chi tiết AI/TTS/FFmpeg, nâng cấp từ bản cài/EXE cũ, quản lý nhiều tập/phiên bản, quy trình 5 bước Studio, thống kê token, log lỗi và kiểm tra mã nguồn.
- [docs/RELEASE_READINESS.md](docs/RELEASE_READINESS.md): báo cáo đánh giá sẵn sàng phát hành `0.1.1`.
- [PRODUCT.md](PRODUCT.md): phạm vi, nền tảng và các cam kết sản phẩm.
- [DESIGN.md](DESIGN.md): hệ thống thiết kế giao diện web Studio 4 cột nền sáng.
- [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): thông tin bản quyền, mã băm và giấy phép của các thành phần bên thứ ba đóng gói trong bản phân phối (Sakuga VFX, phông chữ Nunito và IBM Plex Mono, React / ReactDOM / scheduler và Tailwind CSS).
- **Tư liệu lịch sử (bản desktop PySide6/Fluent đã ngừng phát triển):** [docs/history/UI_REDESIGN_REPORT.md](docs/history/UI_REDESIGN_REPORT.md), [docs/history/ANTIGRAVITY_HANDOFF.md](docs/history/ANTIGRAVITY_HANDOFF.md).

## Cấu trúc mã nguồn

```text
docs/                       # Hướng dẫn sử dụng, báo cáo phát hành và tư liệu lịch sử
frontend/                   # npm workspace của React và Tailwind CSS
├── package.json
├── tailwind.config.cjs
├── scripts/                # Dựng HTML, JavaScript và CSS
└── src/
    ├── main.jsx            # Điểm vào trình duyệt
    ├── app/                # Khởi tạo ứng dụng và khung Studio
    ├── features/           # studio/, reader/, player/, voices/, settings/
    ├── shared/             # Các thành phần React và Sakuga dùng chung
    ├── i18n/               # Bản dịch và định dạng theo ngôn ngữ
    └── styles/             # Tailwind và CSS chủ đề
src/story_audiobook/        # Gói Python
├── web/
│   ├── app.py              # Tạo ứng dụng FastAPI và đăng ký các router
│   ├── routers/            # Endpoint theo chức năng
│   ├── middleware.py       # Kiểm tra truy cập cục bộ và ngôn ngữ yêu cầu
│   ├── http_server.py      # Vòng đời máy chủ Uvicorn
│   └── static/             # Tài nguyên đóng gói, phục vụ qua /assets/
├── projects/               # Dự án SQLite, tập, chương và các bản chạy
├── pipeline/               # Phân tích, dịch và điều phối năm bước
├── chat/                   # Kết nối AI và thống kê token
└── speech/                 # Giọng đọc, tổng hợp và ghép âm thanh
tests/                      # Kiểm thử Python và các hành trình trình duyệt trong e2e/
scripts/test-web-e2e.ps1    # Chạy bộ kiểm thử web từ thư mục gốc
```

Mã tích hợp Python có thể tạo ứng dụng qua `story_audiobook.web.create_app`. Router Studio nằm trong `story_audiobook.web.routers.studio`. Đường dẫn `story_audiobook.web.studio_routes` cũng xuất các hàm `build_studio_router` và `parse_optional_query_language` để các script dùng bản trước tiếp tục chạy.
