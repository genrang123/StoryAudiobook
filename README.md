# StoryAudiobook

Ứng dụng Windows phân tích truyện, sửa bản dịch và tạo MP3 theo chương. Dự án nằm trên máy; phân tích và dịch chỉ gửi dữ liệu đến máy chủ tương thích OpenAI đã được cấp quyền. Tạo audio dùng Python và model local, không gửi văn bản đến dịch vụ TTS.

Mở bản đóng gói tại `dist/FluentUI/StoryAudiobook.exe`. Bản đóng gói có giao diện studio mới; xem [báo cáo giao diện và ảnh chụp](UI_REDESIGN_REPORT.md). Timeout mặc định cho yêu cầu chat là 180 giây mỗi lượt. Không cần Python của app để mở dự án hay phát MP3 đã có. Để tạo MP3 mới, cần FFmpeg có `libmp3lame` trong `PATH`, Python của model và snapshot trên máy.

Mở **Công cụ → Thống kê token…** để xem loại yêu cầu nào dùng nhiều token nhất trong toàn thư viện, kể cả khi app đang chạy. Bảng xếp theo tổng token vào + ra. Mỗi lượt gửi mới hoặc gửi lại có một bản ghi trong `token-usage.db`, gồm thời điểm, loại yêu cầu và số token máy chủ báo; bộ đếm không lưu truyện hay API key. Số liệu cũ nằm ở mục **Chưa phân loại (bản cũ)**. Nếu thiếu số liệu, app cộng phần biết được và đánh dấu lượt thiếu. TTS cục bộ không dùng token chat.

## Từ EPUB đến sách nói tiếng Việt

1. Bấm **Tạo dự án…**, nhập **Tên bộ truyện**, rồi bấm **Thêm tập EPUB…**. Mỗi bộ truyện là một dự án. Tên hiển thị không phải tên thư mục; dùng **Dự án → Đổi tên bộ truyện…** để đổi tên mà không di chuyển dữ liệu.
   Nhấp đúp vào tên bộ trong **Danh sách dự án** để mở lại. Nếu thấy dòng **Nhập … lần chạy cũ…**, chọn dòng đó, đặt tên bộ và chọn rõ lần nào làm bản chính. App nhập bản sao tại máy; không xóa bản gốc, không chọn lần có số lớn nhất thay bạn.
   Khi tải lại thư viện, app chỉ hiện mục có `project.db` tại đường dẫn đã lưu. Nếu dự án ở ổ rời, kết nối lại ổ và mở lại app để mục đó xuất hiện. Bộ lọc không xóa dữ liệu dự án.
   Để xóa hẳn, chọn một bộ truyện trong thư viện rồi mở **⋯ → Xóa dự án đã chọn…**, hoặc dùng **Dự án → Xóa dự án đang mở…**. Kiểm tra đường dẫn và nhập đúng tên bộ truyện. Lệnh này xóa mọi tệp trong thư mục dự án, không qua Thùng rác; các tệp bên ngoài được giữ nguyên.
2. **Phase 1, dịch và phân vai:** app dịch và phân đoạn từng chương, đối chiếu danh tính rồi gán giọng. App dừng ở tab **Phân vai** để bạn nghe mẫu, sửa giọng hoặc người nói. Bấm **Duyệt giọng và xem bản dịch** để chuyển sang bước duyệt bản dịch.
   Mỗi bộ truyện có registry nhân vật với ID ổn định, tên chuẩn, biệt danh, giới tính và đặc điểm. Đổi tên không đổi ID hay giọng đã gán. Khi POV ngôi thứ nhất đã gắn với nhân vật, code dùng cùng giọng cho lời kể, nội tâm và lời thoại của nhân vật đó. Người kể ngôi thứ ba độc lập vẫn dùng giọng riêng; app không mặc định người kể là nhân vật chính.
3. **Phase 2, duyệt bản dịch:** bản dịch đã tạo ở phase 1. Đọc, sửa rồi bấm **Duyệt bản dịch và tạo MP3**. Chạy lại bước này sẽ dịch và đối chiếu lại chương được chọn, giữ sửa tay và giọng đã lưu; nếu xuất hiện vai mới, cần duyệt phân vai lại.
4. **Phase 3, TTS:** app tạo MP3 từng chương và xuất bản dịch, rồi dừng để nghe kiểm tra. Bấm **Duyệt audio và hoàn tất** để kết thúc. Trong thư mục dự án, `audio/vi/` chứa MP3, `ban-dich.vi.txt` là bản dịch. Mở lại dự án không cần thêm lại EPUB và không bỏ qua bước duyệt đang chờ.

Thanh phase nằm trên vùng làm việc và ghi rõ phạm vi đang xử lý. Chọn phase rồi bấm **Chạy lại toàn phase…**, hoặc với phase 1 và 2, chọn chương trong phạm vi đó ở cột trái rồi bấm **Chạy lại chương đang chọn…**. Nút **Tiếp tục** ở đầu dự án chọn tập đang xem làm phạm vi xử lý; **Công cụ → Tiếp tục cả bộ…** chọn cả bộ. App chỉ gửi lại chương được chọn, giữ sửa tay và giọng đã lưu dùng chung; các bước phía sau của chương đó cần chạy và duyệt lại. Chạy lại có thể tính phí AI. Chương khác không bị gửi lại chỉ vì bạn thử lại một chương.

**Thêm tập tiếp theo:** mở **⋯** cạnh tên tập rồi chọn **Thêm tập EPUB…**. Các tập dùng chung nhân vật, biệt danh và phân vai theo ngôn ngữ. Khi nhân vật xuất hiện lại, app dùng giọng đã lưu; nếu model không còn giọng đó, app báo để bạn chọn thay vì tự đổi. MP3 các chương mới tiếp tục số thứ tự của cả bộ. Bản dịch gộp nằm ở `ban-dich-bo.vi.txt`, không ghi đè `ban-dich.vi.txt` của tập 1.

Chọn tập ở cột trái để chỉ hiện các chương của tập đó. Nút **Lần N · Bản chính/Bản thử** mở lịch sử của tập để tạo lần mới, đổi bản chính hoặc xóa một lần xử lý. Đổi tập để đọc không khởi động AI hay thay đổi phạm vi của tác vụ đang chạy.

**Xóa một lần chạy:** bấm nút **Lần N**, chọn lần cần xóa rồi bấm **Xóa lần này…**. Nếu xóa lần đang mở, app quay về bản chính mà không chạy lại. Muốn xóa bản chính cũ, hãy đặt lần khác làm bản chính trước; mỗi tập phải giữ ít nhất một lần chạy.

**Xóa riêng một tập:** chọn tập, mở **⋯ → Xóa tập khỏi dự án…** rồi kiểm tra tên tập và số chương trước khi xác nhận. App giữ các tập còn lại và giọng nhân vật dùng chung. Xóa tập cuối vẫn giữ dự án để thêm EPUB khác. Tệp xuất riêng hoặc đã sửa tay không tự cập nhật; hãy xuất lại nếu cần bản không chứa tập vừa xóa.

App lưu tóm tắt theo tập từ kết quả phân tích. Khi phân tích hoặc dịch tập sau, app gửi phần tóm tắt có giới hạn của các tập trước làm ngữ cảnh, không gửi lại toàn bộ EPUB cũ. Tóm tắt không phải bằng chứng để gán một câu thoại; vẫn phải đối chiếu chương đang đọc.

Nút ở đầu dự án thay đổi theo trạng thái: **Thêm tập EPUB…**, **Tiếp tục**, **Duyệt phase 1**, **Duyệt bản dịch**, **Duyệt audio**, **Gửi lại phần chưa rõ** hoặc **Nghe sách nói**. Nút duyệt ở đầu dự án mở kết quả để xem; dùng nút duyệt trên thanh phase để xác nhận chạy bước tiếp theo. Nút đầu dự án xử lý hoặc phát MP3 của tập đang xem. Để chạy và xuất bản dịch gộp, dùng **Công cụ → Tiếp tục cả bộ…**. Dùng **Dự án → Về thư viện** hoặc **Dự án → Chuyển dự án** để mở bộ khác.

Trong giao diện studio, chọn **Đọc và sửa**, **Hồ sơ**, **Phân vai** hoặc **Xuất và nghe** ở cột trái. Hai khung đọc phía trên chỉ cho xem nguyên văn chương và bản dịch đoạn đang chọn. Bấm **Đoạn và người nói** để mở bảng, lọc đoạn và lưu người nói; dùng **Sửa bản dịch** để mở ô sửa riêng rồi bấm **Lưu bản dịch**. **Hồ sơ** tách thành **Nhân vật**, **Thuật ngữ** và **Dữ kiện**. **Phân vai** có chế độ theo nhân vật hoặc nhóm theo giọng, dùng một bộ chọn cho vai đang chọn thay vì một ô chọn trên mỗi dòng. Giao diện studio dùng nền tối và điểm nhấn tím cố định.

Trong khi app phân tích, chọn chương đã có kết quả để đọc. Không cần bấm **Tạm dừng** hay chờ các chương trước đó. Xem kết quả không gửi thêm yêu cầu AI. Muốn sửa kết quả, hãy chờ tác vụ dừng.

Pipeline xử lý tuần tự theo chương để chương sau dùng registry đã xác nhận ở chương trước. Mỗi phần nguồn khoảng 1.000–1.500 từ, kèm tối đa 250 từ cuối phần trước làm ngữ cảnh. Model trả các phân đoạn `narration`, `inner_thought`, `dialogue`, mã người nói, cảm xúc và bản dịch. App kiểm tra dải số câu phủ đủ nguyên văn trước khi lưu.

Một mô tả chưa rõ như `the red hair boy` chỉ nhận mã tạm `TEMP_*`, không tạo ngay hồ sơ nhân vật. Sau khi nhận đủ các phần của chương, app gửi một yêu cầu đối chiếu các mã tạm với registry. Mô tả được xác nhận là Sudou sẽ trở thành biệt danh của Sudou và dùng lại ở chương sau. Chỉ cá nhân có tên riêng và bằng chứng lặp lại mới được tạo thành nhân vật chính thức.

`SYS_NARRATOR`, `SYS_CROWD`, `SYS_EXTRA_MALE`, `SYS_EXTRA_FEMALE` là vai cố định do code quản lý, không phải hồ sơ nhân vật. Nhóm như `Ike and friends`, `noisy crowd`, `students` dùng vai đám đông. ID không hợp lệ dùng vai phụ an toàn và để cảnh báo **kiểm tra danh tính** trong bảng đoạn. Đưa chuột lên vai để xem ID, POV và cảm xúc, hoặc lên cờ cảnh báo để đọc chi tiết.

Trong **Hồ sơ**, vẫn có thể xem trích đoạn rồi gộp hai hồ sơ hoặc giữ riêng. Gộp thủ công cập nhật ID người nói, POV, biệt danh và phân vai; hãy kiểm tra kỹ khi hai người cùng họ. Vai đã sửa tay và bản dịch đã sửa tay được giữ khi chạy lại. Giọng đã lưu được giữ; MP3 chịu ảnh hưởng cần tạo lại.

**Xưng hô theo người nghe.** App lưu riêng từng chiều, theo ngôn ngữ dịch. Ví dụ, Ayanokouji có thể xưng *tôi* với Suzune nhưng xưng *em* với cô Chabashira. Một lượt nói với nhóm, nói một mình hoặc chưa rõ người nghe không dùng quy ước của một cá nhân. Đây là từ ưu tiên khi cần đại từ, không phải lệnh chèn đại từ vào mọi câu.

Quy tắc xưng hô đã lưu, thuật ngữ và dữ kiện liên quan được gửi trong lượt dịch và phân đoạn. Bạn có thể sửa ngoại lệ theo cảnh hoặc mốc truyện và xuất/nhập mặc định sang tập khác. Sau khi đổi quy tắc, chạy lại bản dịch bị đánh dấu cũ; bản dịch sửa tay không bị ghi đè.

Trong Quick, bật **Duyệt xưng hô đã lưu trước khi dịch** để xem quy tắc trước lượt dịch và phân đoạn đầu tiên. Sau khi có kịch bản, có thể sửa người nghe hoặc quy tắc rồi chạy lại phần bị đánh dấu cũ trước khi duyệt bản dịch.

Với `9router.sondoan.dev`, app yêu cầu streaming để gateway có thể trả dữ liệu trong lúc model xử lý. App chấp nhận `[DONE]` hoặc kết nối đóng sau `finish_reason: "stop"`, rồi kiểm tra JSON trước khi lưu. Các máy chủ khác vẫn dùng phản hồi JSON thông thường.

Lỗi kết nối trước khi gửi được tự thử lại tối đa 3 lần sau lần đầu, chờ 1 giây giữa các lượt. Nếu yêu cầu đã gửi mà hết thời gian chờ hoặc kết nối bị ngắt, app dừng và yêu cầu xác nhận trước khi gửi lại vì máy chủ có thể đã tính phí. Quy tắc này áp dụng cho mọi máy chủ, cả Quick và GOAL. Lỗi HTTP không tự thử lại; lỗi dữ liệu dùng quy tắc kiểm tra đầu ra riêng bên dưới. Đóng và ngắt chờ AI sẽ hủy cả các lượt thử lại.

Với 9router, app gửi cấu trúc JSON cần trả ngay trong hướng dẫn cho model, kể cả ở chế độ `json_schema`. App bỏ khung Markdown bao ngoài trước khi đọc JSON; dữ liệu sai cấu trúc vẫn bị từ chối.

Với pipeline kịch bản, JSON sai cấu trúc, dải câu sai hoặc dữ liệu đối chiếu thiếu bằng chứng đều dùng giới hạn chung 4 lượt cho mỗi yêu cầu, kể cả GOAL. Hết lượt, app dừng trước TTS và giữ phần đã nhận hợp lệ. Đây không phải cam kết AI luôn nhận diện đúng; cảnh báo và bước duyệt vẫn cần thiết. Mỗi lượt gửi lại có thể tính phí.

GOAL có thể tự bắt đầu dịch và phân đoạn khi lưu cài đặt hoặc mở lại dự án chưa xử lý. Với dự án thủ công, app xử lý hết các chương được chọn. Với luồng EPUB tiếng Việt, Quick và GOAL đều dừng sau từng phase để bạn duyệt giọng, bản dịch rồi audio; không tự chuyển sang TTS. Cần cấu hình và cấp quyền máy chủ trước; luồng tạo MP3 cần TTS hoạt động.

Trước khi gọi TTS, app kiểm tra lại toàn bộ kịch bản và bản dịch. Dải nguồn thiếu, bản dịch thiếu/cũ hoặc yêu cầu đối chiếu chưa xong sẽ chặn tạo audio. Không gọi AI trong bước render để âm thầm sửa người nói hoặc phát sinh phí.

**Tạm dừng** giữ các yêu cầu AI đang chờ để nhận kết quả. Nếu muốn thoát ngay khi đang chờ phản hồi AI, bấm **×** và xác nhận đóng. App ngắt chờ, lưu tiến độ rồi nhả khóa dự án. Đoạn đã gửi nhưng chưa có kết quả cần xác nhận trước khi gửi lại.

Mở **Công cụ → Xem tệp log lỗi…** để đọc `chat-errors.jsonl` cạnh `project.db`. Mỗi lần xử lý đoạn bị lỗi, nếu có nội dung HTTP trả về, `response_file` trỏ tới tệp riêng trong `error-responses/` của dự án. App giữ tối đa 1 MiB đầu; `response_truncated` cho biết nội dung bị cắt. Tệp có thể chứa nguyên văn truyện hoặc chi tiết nội bộ của máy chủ. Kiểm tra trước khi chia sẻ; có thể xóa thư mục này mà không ảnh hưởng tiến trình. Không lưu request hoặc header; không tạo tệp cho lần thành công, lỗi cũ hay lỗi không có nội dung trả về.

## Điều hướng trong giao diện studio

- **Thư viện:** tìm theo tên hoặc đường dẫn; chọn dự án rồi bấm mở, nhấp đúp hoặc Enter. Bộ lọc không xóa dự án.
- **Ngữ cảnh:** tập đang xem, lần chạy và bản đọc là các lựa chọn riêng. Đổi chương để đọc không đổi phạm vi của worker đang chạy.
- **Thanh phase:** phân biệt phase đang xem, phase đang chạy và chờ duyệt. Các lệnh duyệt, chạy lại một chương, chạy lại toàn phase và tạm dừng vẫn dùng điều kiện của workflow hiện có.
- **Bộ lọc:** khi lọc đoạn hoặc vai, lệnh lưu nhắm vào dòng còn hiển thị; không có kết quả thì các ô sửa liên quan bị khóa. Thuật ngữ chỉ ghi xuống dự án khi bấm lưu, kể cả những dòng đang bị bộ lọc ẩn.
- **Xưng hô & Người nghe:** mở từ cột trái. Hội thoại, hàng đợi rà soát và danh sách quy tắc có tìm kiếm riêng; phần nhập quy tắc có thể mở khi cần. Lưu người nghe, lưu quy tắc, lưu bản dịch tay và xác nhận giữ bản dịch vẫn là các thao tác riêng.
- **Cài đặt:** năm mục Kết nối AI, Giọng đọc offline, Ngôn ngữ, Tự động hóa và Chi phí. Chuyển mục không làm mất dữ liệu đang nhập; **Lưu** và **Hủy** giữ nguyên ý nghĩa. Đơn giá vẫn tính trên 1.000 token, không tự gán loại tiền.
- **Nhật ký tiến trình:** nút ở thanh trạng thái mở hoặc thu bảng log có thể đổi chiều cao. Thu bảng không xóa log và không dừng tác vụ.

Ảnh chụp đủ các workspace, năm mục cài đặt, chờ duyệt, worker đang hoạt động và nhật ký mở rộng nằm trong `build/ui-redesign/`. Đây là ảnh chạy mã nguồn với dự án kiểm tra tạm, không phải kết quả AI/TTS thật. Xem [báo cáo kỹ thuật](UI_REDESIGN_REPORT.md) để biết các kiểm tra đã chạy và giới hạn DPI.

## Chạy từ mã nguồn

Trong thư mục `StoryAudiobook`, dùng Python 3.11 hoặc 3.12 x64:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e '.[dev]'
.venv\Scripts\python -m story_audiobook
```

## Cài giọng local

Trong dự án, mở **Công cụ → Cài đặt…** rồi chọn engine. App tự điền Python và model có sẵn trong `runtime/` của ứng dụng, kể cả khi EXE nằm trong `dist/FluentUI/`. Mỗi engine nhớ riêng Python, model, thiết bị và HF cache; đổi qua lại không phải chép đường dẫn. Cấu hình đang dùng trước khi nâng cấp được giữ nguyên. Bấm **Lưu** để áp dụng các thay đổi; **Hủy** không đổi cấu hình đã lưu.

App nhận `runtime/venv/Scripts/python.exe` và snapshot VieNeu mà `runtime/models/models--pnnbao-ump--VieNeu-TTS-v3-Turbo/refs/main` trỏ tới; OmniVoice dùng `runtime/omnivoice/Scripts/python.exe` và `runtime/models/OmniVoice`; Kokoro dùng `runtime/kokoro/Scripts/python.exe` và `runtime/models/Kokoro` nếu có. Nếu cài ở nơi khác, dùng nút **Chọn…** một lần cho engine đó. App không tự tải model hoặc cài môi trường Python. Cấu hình mới mặc định dùng CPU; chọn CUDA một lần nếu máy và runtime hỗ trợ, app sẽ nhớ lựa chọn này cho engine đó.

| Engine | Cần chọn |
| --- | --- |
| VieNeu v3 Turbo | Môi trường đã cài `vieneu`, thư mục snapshot và thư mục Hugging Face cache của snapshot. Bản EXE đã nạp được 25 giọng tiếng Việt và tạo WAV trên CPU với `vieneu` 3.8.4. |
| Kokoro | Môi trường đã cài `sherpa-onnx` và bộ [Kokoro ONNX](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro.html) có giọng và dữ liệu phát âm cho ngôn ngữ cần đọc. Chưa thử snapshot thật cho tiếng Anh và Quan thoại. |
| OmniVoice | Môi trường đã cài `omnivoice==0.2.1` và PyTorch; snapshot [k2-fsa/OmniVoice](https://huggingface.co/k2-fsa/OmniVoice) gồm cả `audio_tokenizer/`. Trên máy phát triển, chọn `runtime/omnivoice/Scripts/python.exe`, `runtime/models/OmniVoice` và `cuda`. Chọn `cpu` nếu không có PyTorch CUDA. Không cần HF cache hay Whisper. |

Sau khi lưu, vào **Phân vai**, chọn bản gốc hoặc bản dịch rồi nạp danh mục. Mỗi engine giữ phân vai và khóa giọng riêng cho từng bản đọc. Chuyển sang OmniVoice không dùng hoặc ghi đè giọng VieNeu; chuyển lại VieNeu sẽ hiện phân vai VieNeu đã lưu. Dự án cũ tự tách các phân vai còn lưu theo engine khi mở. Nghe câu mẫu trước khi khóa giọng. Đổi model trong cùng engine mà model mới không có mã giọng đã lưu thì chọn lại giọng cho vai đó.

OmniVoice không có giọng đặt tên sẵn. Trong **Phân vai**, chọn bản gốc hoặc bản dịch rồi bấm **AI tạo và gán giọng OmniVoice**. App gửi tên vai và vài câu mẫu cho máy chủ đã cấp quyền. OmniVoice tạo WAV trên máy, gán cho vai chưa có giọng trong tập đã chọn và giữ nguyên mọi giọng đã lưu. Nếu tạm dừng, bấm lại nút để tiếp tục từ vai còn thiếu; app dùng lại thiết kế đã nhận. Quick và GOAL cũng tự tạo giọng khi dùng OmniVoice, không cần tạo sẵn một giọng tiếng Việt. Quick vẫn chờ duyệt trước khi tạo MP3.

Khi chọn một vai hoặc đổi giọng trong bảng **Phân vai**, khung **Giọng OmniVoice đang chọn** hiển thị mô tả dùng để tạo giọng và lời câu mẫu. Bấm **Nghe WAV mẫu** để phát đúng WAV đã lưu, không nạp model hoặc tổng hợp lại. Mô tả được lưu cùng giọng và vẫn xem được sau khi nạp lại danh mục. Giọng cũ chưa lưu mô tả hoặc giọng nhập từ WAV vẫn nghe được; app báo rõ khi không có mô tả, không tự gọi AI để đoán lại.

Dùng **Thêm giọng OmniVoice…** nếu muốn tự chọn nhãn như `female, middle-aged, low pitch` hoặc nhập WAV dài 1–20 giây và lời đúng như bản thu. Nghe thử, chọn giọng cho vai rồi lưu hoặc khóa. App dùng lại cùng mẫu qua các chương.

Bản đóng gói hiện tại là `dist/FluentUI/StoryAudiobook.exe`, đã có tự điền và ghi nhớ cấu hình riêng cho từng engine. `StoryAudiobook-OmniVoice.exe` là bản sao cũ, không được cập nhật trong lần build này; hãy dùng EXE gốc. Tên EXE không chọn engine. Để dùng OmniVoice, chọn engine trong **Cài đặt** rồi lưu. Nếu đang ở giao diện Quick và muốn đổi sang **Bản gốc**, bật điều khiển thủ công để hiện lựa chọn bản đọc.

Giọng OmniVoice nằm trong `omnivoice-voices/` cạnh các thư mục dự án của thư viện mặc định (`Documents/StoryAudiobook`). Sao lưu thư mục này cùng dự án nếu muốn tạo thêm audio trên máy khác. Các WAV mẫu dùng ở máy, không gửi lên chat; nếu bật AI đề xuất giọng, máy chủ vẫn nhận tên giọng và thông tin phân vai như với engine khác.

Mã ngôn ngữ chung như `en` cho phép cả giọng `en-US` và `en-GB`. Nếu chọn `en-US` cho bản đọc, app không cho chọn hoặc đề xuất giọng khai báo `en-GB`. Nút nghe mẫu trong **Cài đặt** ưu tiên ngôn ngữ gốc rồi đến ngôn ngữ đích. Nếu model không hỗ trợ cả hai, app báo lỗi thay vì đọc mẫu bằng ngôn ngữ khác.

App nạp một engine tại một thời điểm. Khi bản gốc và bản dịch dùng hai engine khác nhau, đổi engine trong **Cài đặt** rồi nạp danh mục cho bản đọc tương ứng. Không cần đổi lại engine để phát MP3 đã có.

## Thao tác theo chương trong trình chỉnh sửa

1. Tạo dự án, rồi mở **Công cụ → Nhập truyện…** để nhập TXT Unicode hoặc EPUB không DRM. Kiểm tra thứ tự và phần được chọn trước khi phân tích. App giữ một bản sao file gốc trong `source/`.
2. Cấu hình Base URL gồm đường dẫn phiên bản của máy chủ, chẳng hạn `http://127.0.0.1:8000/v1`, tên model và chế độ JSON. App gọi `/chat/completions`. Khóa nằm trong Windows Credential Manager, không nằm trong dự án. Nút thử kết nối gửi một mẫu không chứa truyện.
3. Mở **Công cụ → Thao tác thủ công** và chọn **Dịch và phân vai** cho một chương. Rà người nói, cảnh báo danh tính và bản dịch, rồi duyệt mẫu trước khi chạy hàng loạt. **Cập nhật bản dịch** chạy lại cùng các pass khi cần; **Tạo audio** chỉ dùng kịch bản hợp lệ đã lưu, không tự gọi AI để sửa.
4. Khi tạm dừng, yêu cầu đã gửi có thể hoàn tất. Nếu app báo không rõ máy chủ đã xử lý, xác nhận riêng trước khi gửi lại; máy chủ có thể tính phí lần nữa. Khi sửa người nói hoặc thuật ngữ, kiểm tra các đoạn dịch bị đánh dấu trước khi tạo lại audio.
5. Chọn giọng theo bản đọc và lưu phần phân vai. File MP3 cũ vẫn mở được sau khi chỉnh bản đọc, nhưng có thể chưa phản ánh thay đổi. Không cần máy chủ AI hay model TTS để mở hoặc phát kết quả đã lưu.

Bảng **Đoạn và người nói** đo độ rộng cột một lần sau khi nạp chương, thay vì đo lại sau mỗi ô. Cách này tránh treo giao diện khi chuyển giữa các chương có nhiều đoạn; không thay đổi dữ liệu đã lưu.

Để sao lưu, đóng cửa sổ dự án rồi chép cả thư mục. Trên máy mới, thiết lập lại môi trường TTS và nhập API key nếu cần. App hỏi lại quyền gửi nếu bạn đổi địa chỉ máy chủ. Không chép riêng `project.db` khi ứng dụng còn mở.

### Ngắt nghỉ theo ngữ cảnh

Khi phân tích nguyên văn hoặc dịch, AI có thể đề xuất nghỉ ngắn hơn hoặc dài hơn ở một số chỗ. App lưu gợi ý riêng cho từng bản đọc, không chèn ký hiệu vào nội dung. Khi tạo MP3, app dùng quy tắc hết câu, đổi lượt và xuống đoạn cho những chỗ không có gợi ý. App đo khoảng lặng có sẵn trong WAV rồi chỉ bù phần còn thiếu; bước này không gọi AI.

Với dự án cũ, mở bằng bản EXE mới rồi chạy lại **Phân tích** cho nguyên văn hoặc **Dịch** cho bản dịch để lấy gợi ý. Sau đó chạy **Tạo audio** cho bản muốn nghe. Nếu chỉ tạo lại audio mà không chạy AI, app dùng quy tắc mặc định. Đoạn dịch đã sửa tay không bị ghi đè; nếu nội dung đoạn đã đổi thì app bỏ gợi ý cũ và dùng quy tắc mặc định cho đoạn đó. MP3 cũ vẫn phát được cho đến khi tạo lại thành công.

Lần tạo lại đầu tiên có thể cần tổng hợp thêm WAV nếu cách chia câu đã đổi. Các WAV có cùng văn bản, giọng, model và ngôn ngữ vẫn được dùng lại; đổi riêng mức nghỉ không tạo lại phần đọc.

Khi mở dự án cũ, app nâng cấu trúc dữ liệu và giữ các chương hiện có ở tập 1. Nếu cần dùng lại bản EXE cũ, hãy đóng app và sao lưu cả thư mục dự án trước khi nâng cấp.

## Kiểm tra và đóng gói

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check src tests
.venv\Scripts\python -m mypy src
.venv\Scripts\python -m PyInstaller --distpath dist\FluentUI --workpath build\FluentUI packaging\story_audiobook.spec
```

Bản đóng gói nằm trong `dist/FluentUI/StoryAudiobook.exe`. Đặc tả và tiêu chí nghiệm thu ở `../01-story-audiobook-plan.md`.

EXE hiện dùng để thử trên máy phát triển. Trước khi phân phối, kiểm tra điều kiện [Qt/PySide6 theo LGPL](https://www.qt.io/development/open-source-lgpl-obligations) và [giấy phép của PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets/tree/PySide6#license). Nhà cung cấp Fluent Widgets công bố bản GPLv3 và giấy phép thương mại riêng. Không có model TTS trong EXE.

Trên máy phát triển, bản EXE đã qua ca tạm dừng và mở lại ba chương với máy chủ loopback. Máy chủ nhận sáu yêu cầu, không yêu cầu nào bị gửi lại. Với VieNeu, đổi giọng của một vai sau khi mở lại bản chép dự án chỉ tạo lại MP3 của chương có vai đó. Các ca này chưa thay cho đối chiếu chất lượng Anh → Việt, Quan thoại → Việt, lượt 300.000 ký tự hay thử trên Windows sạch. Xem [nhật ký kiểm chứng](decisions.tsv).

Để nghe đối chiếu VieNeu tiếng Việt, mở [MP3 bốn vai](example/vieneu-acceptance.vi.mp3) cùng [nguyên văn](example/vieneu-acceptance.vi.txt). Thứ tự giọng cần nghe là người kể, bà Hạnh, con bà Hạnh, người kể, người chưa xác định, người kể. FFmpeg giải mã được tệp; phát âm và chuyển vai vẫn cần người nghe duyệt.

Hai cảnh đã được phân tích và dịch bằng `hermes`. Các mẫu dưới đây cần đọc và nghe duyệt trước khi chạy ca 300.000 ký tự.

| Cảnh | Nguyên văn | Hồ sơ | Bản dịch Việt | MP3 tiếng Việt |
| --- | --- | --- | --- | --- |
| Tiếng Anh | [TXT](example/acceptance.en.txt) | [Markdown](example/hermes-review/en/profile.md) | [TXT](example/hermes-review/en/translation.vi.txt) | [29,76 giây](example/hermes-review/en/audio/vi/0001.mp3) |
| Quan thoại | [TXT](example/acceptance.zh.txt) | [Markdown](example/hermes-review/zh/profile.md) | [TXT](example/hermes-review/zh/translation.vi.txt) | [34,32 giây](example/hermes-review/zh/audio/vi/0001.mp3) |

Mỗi cảnh có tám đoạn. Khi đối chiếu, kiểm tra Cáo Nhỏ là Tom, Tiểu Mãn là A Thành, và hai người con đổi cách xưng hô khi nói với mẹ hoặc người ngoài. Câu dặn đừng bật hoặc khêu đèn dùng giọng Phạm Tuyên cho vai chưa xác định. Người kể dùng Thiện Minh, hai người mẹ dùng Ngọc Huyền và hai người con dùng Hải Đăng. FFmpeg đã giải mã cả hai MP3; chưa nghe duyệt và chưa có audio bản gốc tiếng Anh hoặc Quan thoại.
