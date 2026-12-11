<a id="readme-top"></a>

<div align="center">
  <img src="src/story_audiobook/web/static/favicon.svg" alt="" width="72" height="72">
  <h1>StoryAudiobook</h1>
  <p>Biến truyện EPUB hoặc PDF thành sách nói nhiều giọng trên Windows.<br>Chọn ấn bản, duyệt lời thoại và xuất MP3 theo chương hoặc cả tập.</p>
  <p><strong><a href="#cai-dat-va-chay">Cài đặt và mở Studio</a></strong></p>
  <p><a href="docs/landing/la-thu-trong-chai.mp3">Nghe bản MP3 mẫu</a> · <a href="docs/HUONG_DAN_NANG_CAO.md">Hướng dẫn nâng cao</a> · <a href="https://github.com/genrang123/StoryAudiobook/issues/new">Báo lỗi hoặc đề xuất</a></p>
</div>

<details>
  <summary><strong>Mục lục</strong></summary>
  <ol>
    <li><a href="#gioi-thieu">Giới thiệu dự án</a></li>
    <li><a href="#cai-dat-va-chay">Cài đặt trên Windows</a></li>
    <li><a href="#su-dung">Tạo sách nói đầu tiên</a></li>
    <li><a href="#giong-doc">Chọn bộ đọc và giọng nhân vật</a></li>
    <li><a href="#hien-trang">Hiện trạng và hướng phát triển</a></li>
    <li><a href="#dong-gop">Phát triển và đóng góp</a> · <a href="#kiem-thu">Kiểm thử</a></li>
    <li><a href="#giay-phep">Giấy phép</a> · <a href="#lien-he">Liên hệ</a> · <a href="#ghi-nhan">Ghi nhận</a></li>
  </ol>
</details>

<a id="gioi-thieu"></a>

## Giới thiệu dự án

StoryAudiobook dành cho người muốn chuyển một cuốn truyện thành audiobook. Studio nhận diện người kể và nhân vật, cho phép gán giọng riêng cho từng vai, rồi tổng hợp và ghép âm thanh ngay trên máy. Bạn có thể tạo nhiều ấn bản từ cùng bản thảo, chẳng hạn giữ một bản đọc tiếng Nhật và làm thêm một bản dịch tiếng Pháp.

![Studio mở truyện Trạm đèn ven biển, với danh sách chương ở bên trái, lời đọc ở giữa và nút tải MP3 gộp ở bên phải.](docs/images/studio-doc-va-nghe.webp)

Trong ví dụ *Trạm đèn ven biển*, ba chương đã được ghép thành một tập. Bản mẫu ở đầu trang là 13 giây tiếng Anh của chương *Lá thư trong chai*. Sau khi tải mã nguồn, mở `docs/index.html` trong trình duyệt để xem trang giới thiệu và phát đoạn mẫu ngoại tuyến.

**14 ngôn ngữ đầu ra:** tiếng Việt (mặc định), Anh (Mỹ), Quan thoại (chữ giản thể), Nhật, Hàn, Pháp, Đức, Tây Ban Nha, Ý, Bồ Đào Nha, Nga, Hindi, Thái và Indonesia. Ngôn ngữ nguồn được xác nhận riêng cho từng tập. Giao diện làm việc của Studio có tiếng Việt và tiếng Anh; trang giới thiệu có đủ 14 ngôn ngữ.

**Công nghệ:** Python, FastAPI và Uvicorn phục vụ Studio tại `127.0.0.1`. Giao diện dùng React 19, Tailwind CSS và các điều khiển Sakuga. SQLite lưu dự án; các bộ đọc cục bộ và FFmpeg tạo tệp âm thanh.

<a id="cai-dat-va-chay"></a>

## Cài đặt trên Windows

Để mở Studio, cài **Python x64 từ 3.11**. Các lệnh PowerShell dưới đây dùng Python 3.12 và Git. Giao diện đã được dựng sẵn trong gói Python.

```powershell
git clone https://github.com/genrang123/StoryAudiobook.git
cd StoryAudiobook
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe -m story_audiobook
```

Giữ cửa sổ PowerShell đang chạy và mở Studio trong trình duyệt. Thư viện mặc định nằm tại `Documents\StoryAudiobook`, kể cả khi Windows chuyển thư mục Documents sang OneDrive. [Mở Studio trên máy này](http://127.0.0.1:8765/)

Trước khi sản xuất cuốn đầu tiên, cấu hình hai mục sau trong **Cài đặt**:

| Mục | Cần chuẩn bị |
| --- | --- |
| **Giọng đọc & FFmpeg** | Cài một bộ đọc phù hợp với ngôn ngữ đích. Thêm FFmpeg có bộ mã hóa `libmp3lame` vào `PATH`, rồi kiểm tra FFmpeg trong Studio. Lần tải mô hình đầu tiên cần Internet. |
| **Kết nối AI** | Nhập Base URL, tên mô hình và khóa API nếu máy chủ yêu cầu. Chọn **Thử kết nối AI**, sau đó **Lưu cài đặt**. Máy chủ cần hỗ trợ API tương thích OpenAI và chấp nhận `max_tokens: 131072`, kể cả với yêu cầu thử kết nối. |

**Dữ liệu gửi đi.** Bước nhập tệp chỉ đọc trên máy. Trước lần gửi AI đầu tiên, Studio hiển thị đích đến để bạn xác nhận. Khi quét trước, máy chủ AI có thể nhận nguyên văn cả tập; khi phân đoạn hoặc dịch, mỗi yêu cầu chứa nguyên chương. Nhà cung cấp AI có thể tính phí. Windows Credential Manager lưu khóa API. Các bước tạo giọng và ghép MP3 chạy cục bộ. [Chi tiết cấu hình](docs/HUONG_DAN_NANG_CAO.md#cai-dat-ban-dau)

<details>
  <summary>Dùng thư viện riêng hoặc mở lại dự án từ bản EXE cũ</summary>

Đóng `StoryAudiobook.exe` để nhả khóa dự án. Nếu truyện cũ nằm trong thư viện mặc định, khởi chạy Studio bằng lệnh trên. Nếu truyện ở nơi khác, truyền **thư mục cha** chứa các dự án:

```powershell
.\.venv\Scripts\python.exe -m story_audiobook --port 8765 --library "D:\SachNoi\ThuVien" --max-upload-mb 100
```

Chạy `python -m story_audiobook --help` bằng Python của môi trường ảo để xem các tùy chọn. [Hướng dẫn nâng cấp và sao lưu](docs/HUONG_DAN_NANG_CAO.md)

</details>

<a id="su-dung"></a>

## Tạo sách nói đầu tiên

1. **Nhập truyện.** Bấm **+ Tạo**, chọn EPUB hoặc PDF có lớp văn bản. Kiểm tra ngôn ngữ gốc của tập và bỏ qua các chương bạn muốn loại khỏi sách nói.
2. **Chọn ấn bản.** Trong **Bản ngôn ngữ**, chọn ngôn ngữ muốn xuất. Studio dịch trực tiếp từ nguyên tác sang ngôn ngữ đó. Nếu hai ngôn ngữ trùng nhau, Studio dùng **Đọc nguyên tác** và bỏ qua bước dịch.
3. **Chạy quy trình.** Bật **Tự động** rồi bấm **Bắt đầu** để chạy năm bước: **Phân tích → Dịch → Gán giọng → Tạo audio → Ghép audio**. Muốn duyệt bản dịch hoặc tự chọn giọng trước khi tạo MP3, hãy chạy từng bước trên thanh tiến trình.
4. **Duyệt và xuất.** Ở bước **Dịch**, đối chiếu nguyên tác với bản dịch, bấm **Sửa câu** hoặc **Nghe thử câu**. Sau khi tạo audio, tải MP3 từng chương từ trình phát hoặc **Tải MP3 gộp** ở cột phải. Nếu sửa lời hoặc đổi giọng sau khi xuất, bạn vẫn có thể nghe **Bản xuất trước** trong lúc chuẩn bị bản mới.

![Nguyên tác tiếng Việt của chương Lá thư trong chai đặt cạnh bản dịch tiếng Anh, với các nút sửa và nghe thử từng câu.](docs/images/doi-chieu-ban-dich.webp)

<a id="giong-doc"></a>

## Chọn bộ đọc và giọng nhân vật

| Bộ đọc | Khi nào nên chọn |
| --- | --- |
| **VieNeu** | Tạo bản đọc tiếng Việt. |
| **Kokoro ONNX** | Tạo bản tiếng Anh hoặc Quan thoại. |
| **eSpeak NG 1.52.0** | Chạy bằng CPU cho 13 ngôn ngữ đích ngoài tiếng Việt. Với tiếng Nhật, Studio giữ kanji trong văn bản và chuyển sang kana khi tổng hợp giọng. |
| **OmniVoice** | Dùng mẫu giọng riêng cho người kể hoặc nhân vật. Studio lọc giọng theo ngôn ngữ của ấn bản. |
| **Supertonic 3** | Tạo bản tiếng Anh bằng CPU. Khi phát hành audio, cần tuân thủ điều khoản công bố giọng do máy tạo. [Giấy phép OpenRAIL](https://huggingface.co/Supertone/supertonic-3/blob/3cadd1ee6394adea1bd021217a0e650ede09a323/LICENSE) |

Để thêm giọng OmniVoice, vào **Cài đặt → Giọng đọc & FFmpeg → OmniVoice → Thêm giọng**. Mỗi người nói cần **1–8 mẫu Trung tính**, dài **1–20 giây mỗi tệp**. Bạn có thể bổ sung mẫu Vui, Buồn và Giận. Chọn các thẻ ngôn ngữ bạn muốn dùng cho giọng đó. Ví dụ, giọng *Mai Anh* trong ảnh có thể được gán cho bản Việt, Anh và Pháp. Có thể sửa các thẻ này mà vẫn dùng lại mẫu âm thanh đã lưu. [Hướng dẫn thêm nhiều giọng cùng lúc](docs/HUONG_DAN_NANG_CAO.md#them-nhieu-giong)

<img src="docs/images/giong-omnivoice.webp" width="400" alt="Biểu mẫu OmniVoice của Mai Anh, với ba ngôn ngữ được chọn và một mẫu giọng trung tính.">

<p align="right"><a href="#readme-top">Về đầu trang ↑</a></p>

<a id="hien-trang"></a>

## Hiện trạng và hướng phát triển

Studio hiện hỗ trợ truyện nhiều tập, nhiều ấn bản trong một dự án và mở lại các bản MP3 đã xuất. Một số thao tác biên tập như tách chương hoặc chỉnh hồ sơ nhân vật ngay trong trình duyệt vẫn chưa có. Bạn có thể xem phạm vi hiện tại và các đề xuất đang được theo dõi tại đây. [Phạm vi sản phẩm](PRODUCT.md) · [Danh sách issue](https://github.com/genrang123/StoryAudiobook/issues)

<a id="dong-gop"></a>

## Phát triển và đóng góp

Khi báo lỗi, hãy ghi bước đang thực hiện, định dạng nguồn, ngôn ngữ đích, bộ đọc và kết quả mong đợi. Một tệp mẫu ngắn giúp tái hiện lỗi mà không cần gửi cả bản thảo. Khi đóng góp mã, tạo nhánh cho thay đổi và mô tả cách kiểm chứng trong pull request. [Mở issue](https://github.com/genrang123/StoryAudiobook/issues/new) · [Pull request](https://github.com/genrang123/StoryAudiobook/pulls)

<a id="build-frontend"></a>

### Dựng giao diện

Dùng **Node.js 22 trở lên** để phát triển giao diện. Trong thư mục gốc của repo, chạy:

```powershell
npm ci
npm run build
npm run check:theme
```

Mã React nằm ở `frontend/src/`. Kết quả build được đóng gói tại `src/story_audiobook/web/static/`. Nếu sửa component Sakuga dùng chung với trang giới thiệu, chạy thêm `npm run build:landing` để cập nhật bản ngoại tuyến trong `docs/landing/`. [Thiết kế Studio](DESIGN.md)

<a id="kiem-thu"></a>

### Kiểm thử

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m ruff check src tests
.\.venv\Scripts\python.exe -m mypy src
.\.venv\Scripts\python.exe -m pyright --pythonpath .venv\Scripts\python.exe src
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\test-web-e2e.ps1 -IncludeHttpRegression
```

Bộ kiểm thử trình duyệt dùng Chrome hoặc Edge cùng các phụ thuộc đã cài bằng `npm ci`. [Đánh giá phát hành 0.1.1](docs/RELEASE_READINESS.md)

<a id="giay-phep"></a>

## Giấy phép

Kho mã hiện chưa công bố giấy phép riêng cho StoryAudiobook. Các thư viện, phông chữ, biểu tượng, mô hình và giọng đọc có điều khoản riêng. Khi phân phối audiobook, kiểm tra giấy phép của bộ đọc và giọng bạn đã dùng. [Thông báo và giấy phép bên thứ ba](THIRD_PARTY_NOTICES.md)

<a id="lien-he"></a>

## Liên hệ

Dùng GitHub Issues để trao đổi với người duy trì, báo lỗi hoặc đề xuất tính năng. [Kho mã StoryAudiobook](https://github.com/genrang123/StoryAudiobook) · [GitHub Issues](https://github.com/genrang123/StoryAudiobook/issues)

<a id="ghi-nhan"></a>

## Ghi nhận

- Các điều khiển tương tác của Studio dùng [Sakuga VFX](https://github.com/finktheartist/sakuga-vfx).
- Biểu tượng cờ cạnh tên ngôn ngữ trên trang giới thiệu lấy từ [flag-icons](https://github.com/lipis/flag-icons).
- Bố cục README được điều chỉnh từ [Best-README-Template](https://github.com/othneildrew/Best-README-Template).

<p align="right"><a href="#readme-top">Về đầu trang ↑</a></p>
