# StoryAudiobook

Ứng dụng Windows phân tích truyện, sửa bản dịch và tạo MP3 theo chương. Dự án nằm trên máy; phân tích và dịch chỉ gửi dữ liệu đến máy chủ tương thích OpenAI đã được cấp quyền. Tạo audio dùng Python và model local, không gửi văn bản đến dịch vụ TTS.

Mở bản đóng gói tại `dist/FluentUI/StoryAudiobook.exe`. Bản đóng gói có giao diện studio mới; xem [báo cáo giao diện và ảnh chụp](UI_REDESIGN_REPORT.md). Timeout chat mặc định là 300 giây cho mỗi lần chờ dữ liệu, kể cả khi đọc stream; không có giới hạn idle riêng 60 giây hay giới hạn tổng thời gian stream. Không cần Python của app để mở dự án hay phát MP3 đã có. Để tạo MP3 mới, cần FFmpeg có `libmp3lame` trong `PATH`, Python của model và snapshot trên máy.

Mở **Công cụ → Thống kê token…** để xem tổng theo loại hoặc tab **100 request tốn token nhất** trong toàn thư viện, kể cả khi app đang chạy. Mỗi lượt tạo mới hoặc sửa lỗi có bản ghi riêng trong `token-usage.db`, gồm thời điểm UTC, loại yêu cầu, model/máy chủ, `request_id` cục bộ, chương/unit và token máy chủ báo. Chọn một request để xem thời gian chuẩn bị, kết nối/TLS, gửi, chờ header, nhận và đọc JSON/schema; mốc token đầu của SSE tính từ lúc bắt đầu và có thể là token suy luận. Các mốc không cộng trực tiếp với nhau. Token suy luận và token cache là phần nằm trong đầu ra/đầu vào, không cộng lại vào tổng. Số liệu thiếu hiện dấu —; tổng chưa đủ hiện phần biết được kèm `+ ?`. Số liệu cũ không được gán ngược model, ID hay thời gian. Bộ đếm không lưu truyện hoặc API key. `request_id` cũng có trong log lỗi để tra đúng lượt gửi, không gửi mã này đến máy chủ. Tổng cũ chưa có từng lượt nằm ở **Chưa phân loại (bản cũ)**. TTS cục bộ không dùng token chat.

## Từ EPUB/PDF đến sách nói tiếng Việt

1. Bấm **Tạo dự án…**, nhập **Tên bộ truyện**, rồi bấm **Thêm tập EPUB/PDF…**. Mỗi bộ truyện là một dự án. PDF cần có lớp văn bản; app không OCR ảnh và không mở PDF mã hóa. Tên hiển thị không phải tên thư mục; dùng **Dự án → Đổi tên bộ truyện…** để đổi tên mà không di chuyển dữ liệu.
   Nhấp đúp vào tên bộ trong **Danh sách dự án** để mở lại. Nếu thấy dòng **Nhập … lần chạy cũ…**, chọn dòng đó, đặt tên bộ và chọn rõ lần nào làm bản chính. App nhập bản sao tại máy; không xóa bản gốc, không chọn lần có số lớn nhất thay bạn.
   Khi tải lại thư viện, app chỉ hiện mục có `project.db` tại đường dẫn đã lưu. Nếu dự án ở ổ rời, kết nối lại ổ và mở lại app để mục đó xuất hiện. Bộ lọc không xóa dữ liệu dự án.
   Để xóa hẳn, chọn một bộ truyện trong thư viện rồi mở **⋯ → Xóa dự án đã chọn…**, hoặc dùng **Dự án → Xóa dự án đang mở…**. Kiểm tra đường dẫn và nhập đúng tên bộ truyện. Lệnh này xóa mọi tệp trong thư mục dự án, không qua Thùng rác; các tệp bên ngoài được giữ nguyên.
2. **Phase 1, dịch và phân vai:** sau khi thêm tập, chọn chương ngoài truyện như lời bạt ở cột trái rồi bấm **Bỏ qua chương**. Chương hiện nhãn **[Bỏ qua]**, không gửi pre-scan, không dịch hoặc tạo audio. Bấm **Chọn lại chương** để đưa vào xử lý lại. Lựa chọn tự lưu trong phiên bản đang mở, không xóa nguồn, bản dịch sửa tay hay MP3 cũ. Đổi lựa chọn không tự chạy AI; bấm **Tiếp tục** khi sẵn sàng. App pre-scan các chương không bị bỏ qua trong tập EPUB/PDF để tìm nhân vật, biệt danh và POV, không dịch ở lượt này. App gán giọng cho nhân vật đã xác nhận, rồi dịch các chương được chọn với giới hạn song song. Cuối phase, app dừng ở tab **Phân vai** để bạn nghe mẫu, sửa giọng hoặc người nói. Bấm **Duyệt giọng và xem bản dịch** để chuyển sang bước duyệt bản dịch.
   Mỗi bộ truyện có registry nhân vật với ID ổn định, tên chuẩn, biệt danh, giới tính và đặc điểm. Đổi tên không đổi ID hay giọng đã gán. Khi POV ngôi thứ nhất đã gắn với nhân vật, code dùng cùng giọng cho lời kể, nội tâm và lời thoại của nhân vật đó. Người kể ngôi thứ ba độc lập vẫn dùng giọng riêng; app không mặc định người kể là nhân vật chính.
3. **Phase 2, duyệt bản dịch:** bản dịch đã tạo ở phase 1. Đọc, sửa rồi bấm **Duyệt bản dịch và tạo MP3**. Chạy lại bước này sẽ dịch và đối chiếu lại chương được chọn, giữ sửa tay và giọng đã lưu; nếu xuất hiện vai mới, cần duyệt phân vai lại.
4. **Phase 3, TTS:** app tạo MP3 từng chương và xuất bản dịch, rồi dừng để nghe kiểm tra. Bấm **Duyệt audio và hoàn tất** để kết thúc. Trong thư mục dự án, `audio/vi/` chứa MP3, `ban-dich.vi.txt` là bản dịch. Mở lại dự án không cần thêm lại EPUB và không bỏ qua bước duyệt đang chờ.

Thanh phase nằm trên vùng làm việc và ghi rõ phạm vi đang xử lý. Chọn phase rồi bấm **Chạy lại toàn phase…**, hoặc với phase 1 và 2, chọn chương trong phạm vi đó ở cột trái rồi bấm **Chạy lại chương đang chọn…**. Nút **Tiếp tục** ở đầu dự án chọn tập đang xem làm phạm vi xử lý; **Công cụ → Tiếp tục cả bộ…** chọn cả bộ. **Chạy lại toàn phase 1** xóa kết quả xử lý, kể cả sửa tay và các mục registry phát sinh từ những tập trong phạm vi, rồi phân tích lại nguồn trước khi dịch. Các tập ngoài phạm vi và phiên bản khác được giữ nguyên. Chạy lại một chương hoặc bấm **Tiếp tục** vẫn dùng cache pre-scan còn hợp lệ và giữ sửa tay. Lần đầu xử lý EPUB/PDF cần gửi các chương không bị bỏ qua của cả tập để pre-scan, kể cả khi chỉ chạy một chương. Đổi lựa chọn chương làm bản quét cũ không còn hợp lệ. Bản dịch gộp đã xuất không tự cập nhật khi bỏ qua chương; hãy xuất lại để loại chương đó khỏi tệp.

**Thêm tập tiếp theo:** mở **⋯** cạnh tên tập rồi chọn **Thêm tập EPUB/PDF…**. Các tập dùng chung nhân vật, biệt danh và phân vai theo ngôn ngữ. Pre-scan tập mới dùng registry đã lưu của cả bộ. Khi nhân vật xuất hiện lại, app dùng giọng đã lưu; nếu model không còn giọng đó, app báo để bạn chọn thay vì tự đổi. MP3 các chương mới tiếp tục số thứ tự của cả bộ. Bản dịch gộp nằm ở `ban-dich-bo.vi.txt`, không ghi đè `ban-dich.vi.txt` của tập 1.

Chọn tập ở cột trái để chỉ hiện các chương của tập đó. Nút **Phiên bản N · Bản chính/Bản thử** quản lý phiên bản của toàn dự án, không phải lịch sử riêng từng tập. Mỗi phiên bản chứa tất cả EPUB/PDF và kết quả của chúng. **Tạo phiên bản mới…** giữ nguồn, bản nguồn đã sửa, cấu hình và quyền máy chủ, nhưng bắt đầu mới cho mọi tập, không lấy lại phân tích, bản dịch, registry, giọng hay trạng thái duyệt từ phiên bản cũ. Các phiên bản cũ và bản chính vẫn được giữ nguyên. Tạo hoặc mở phiên bản không gọi API và không tự bắt đầu xử lý. Đổi tập để đọc cũng không khởi động AI hay thay đổi phạm vi tác vụ đang chạy.

**Tiếp tục hay chạy lại một tập:** trong hộp phiên bản, **Tiếp tục tập đang xem…** giữ kết quả đã có và chỉ xử lý tập đang xem trong phiên bản đang mở. **Chạy lại từ đầu tập đang xem…** yêu cầu xác nhận xóa toàn bộ kết quả xử lý của riêng tập đó, kể cả bản dịch và phân vai sửa tay, MP3, trạng thái duyệt và các mục registry phát sinh từ tập đó, rồi chạy phase 1. Nguồn và bản nguồn đã sửa được giữ nguyên. Kết quả các tập khác trong cùng phiên bản và mọi phiên bản khác không bị xóa. Tiếp tục hoặc chạy lại có thể gọi API tính phí.

Với dữ liệu cũ chưa lưu nguồn gốc thay đổi danh bạ theo tập, app chỉ dọn các nhân vật có bằng chứng trong tập đang đặt lại và khôi phục thông tin từ kết quả quét của tập khác. Những hồ sơ không xác định được nguồn gốc được giữ để tránh xóa nhầm. Tạo phiên bản mới nếu cần danh bạ hoàn toàn sạch.

**Xóa một phiên bản:** bấm nút **Phiên bản N**, chọn phiên bản cần xóa rồi bấm **Xóa phiên bản này…**. Với phiên bản mới, lệnh này xóa kết quả của mọi tập và các bản sao nguồn EPUB/PDF riêng trong phiên bản đó. Nguồn và kết quả của các phiên bản khác không bị ảnh hưởng. Phiên bản gốc chỉ được ẩn khi xóa khỏi danh sách; cơ sở dữ liệu, nguồn và tệp xuất cũ vẫn được giữ để bảo toàn dữ liệu. Nếu xóa phiên bản đang mở, app quay về bản chính mà không chạy lại. Muốn xóa bản chính cũ, hãy đặt phiên bản khác làm bản chính trước; mỗi dự án phải giữ ít nhất một phiên bản. Lịch sử từng tập từ dự án cũ không tự ghép thành những phiên bản dự án phỏng đoán.

**Xóa riêng một tập:** chọn tập, mở **⋯ → Xóa tập khỏi dự án…** rồi kiểm tra tên tập và số chương trước khi xác nhận. App giữ các tập còn lại và giọng nhân vật dùng chung. Xóa tập cuối vẫn giữ dự án để thêm EPUB khác. Tệp xuất riêng hoặc đã sửa tay không tự cập nhật; hãy xuất lại nếu cần bản không chứa tập vừa xóa.

App lưu tóm tắt theo tập từ kết quả phân tích. Khi phân tích hoặc dịch tập sau, app gửi phần tóm tắt có giới hạn của các tập trước làm ngữ cảnh, không gửi lại toàn bộ EPUB cũ. Tóm tắt không phải bằng chứng để gán một câu thoại; vẫn phải đối chiếu chương đang đọc.

Nút ở đầu dự án thay đổi theo trạng thái: **Thêm tập EPUB/PDF…**, **Tiếp tục**, **Duyệt phase 1**, **Duyệt bản dịch**, **Duyệt audio**, **Gửi lại phần chưa rõ** hoặc **Nghe sách nói**. Nút duyệt ở đầu dự án mở kết quả để xem; dùng nút duyệt trên thanh phase để xác nhận chạy bước tiếp theo. Nút đầu dự án xử lý hoặc phát MP3 của tập đang xem. Để chạy và xuất bản dịch gộp, dùng **Công cụ → Tiếp tục cả bộ…**. Dùng **Dự án → Về thư viện** hoặc **Dự án → Chuyển dự án** để mở bộ khác.

Trong giao diện studio, chọn **Đọc và sửa**, **Hồ sơ**, **Phân vai** hoặc **Xuất và nghe** ở cột trái. Hai khung đọc phía trên chỉ cho xem nguyên văn chương và bản dịch đoạn đang chọn. Bấm **Đoạn và người nói** để mở bảng, lọc đoạn và lưu người nói; dùng **Sửa bản dịch** để mở ô sửa riêng rồi bấm **Lưu bản dịch**. **Hồ sơ** tách thành **Nhân vật**, **Thuật ngữ** và **Dữ kiện**. **Phân vai** có chế độ theo nhân vật hoặc nhóm theo giọng, dùng một bộ chọn cho vai đang chọn thay vì một ô chọn trên mỗi dòng. Giao diện studio dùng nền tối và điểm nhấn tím cố định.

Trong khi app phân tích, chọn chương đã có kết quả để đọc. Không cần bấm **Tạm dừng** hay chờ các chương trước đó. Xem kết quả không gửi thêm yêu cầu AI. Muốn sửa kết quả, hãy chờ tác vụ dừng.

Sau pre-scan thành công, EPUB/PDF xử lý mặc định 3 chương đồng thời. Chọn **Cài đặt → Kết nối AI → Số chương đồng thời** để đổi từ 1 đến 8. Mỗi worker dùng kết nối SQLite riêng; cập nhật registry và tiến độ được khóa khi ghi. TXT/web vẫn xử lý tuần tự để chương sau dùng registry đã xác nhận ở chương trước. Mỗi chương dùng hai request riêng: **Phân đoạn** trả ranh giới câu, loại đoạn, người nói/người nghe, cảm xúc và bằng chứng, không trả bản dịch; **Dịch** chỉ trả bản dịch theo ID các phân đoạn đã kiểm tra. App lưu kết quả phân đoạn trước khi gửi dịch, nên tạm dừng hoặc lỗi dịch không cần phân đoạn lại. Cả hai lượt gửi nguồn toàn chương, không tự chia nhỏ khi vượt giới hạn model. Bản dịch từ kịch bản cũ đã lưu vẫn được dùng lại; lỗi metadata được sửa riêng, không tự dịch lại.

Output phân đoạn dùng mã ngắn riêng cho từng request như `c1`, `c2`, `n`; app mở rộng về ID thật trước khi kiểm tra và lưu. Người nghe đã biết, cảm xúc khác `neutral` và trích dẫn bằng chứng vẫn được giữ. Model có thể bỏ cảm xúc trung tính, cặp người nghe chưa rõ và các mảng dữ kiện/bí danh/nghỉ rỗng. Nếu pre-scan đã xác nhận POV cho chương, model không cần lặp POV ở mỗi đoạn; POV trả thêm phải khớp đầy đủ, mâu thuẫn sẽ bị từ chối. Khi chưa có POV cố định, vẫn bắt buộc POV từng đoạn và cho phép đổi POV. Lượt dịch chỉ được trả `id` và `text_vi`, không được đổi metadata hoặc ranh giới đoạn. Receipt lưu ID thật, nên bản đã hoàn tất không cần gửi lại chỉ vì đổi định dạng JSON.

Nếu AI trả bản dịch theo từng câu nguồn thay vì từng phân đoạn, app tự ghép theo ranh giới câu đã chốt, giữ nguyên người nói, POV và cảm xúc. Chỉ ghép khi đủ toàn bộ ID câu nguồn đúng thứ tự, không thiếu/lặp và không có bản dịch rỗng. Phản hồi theo câu đã lưu do lỗi này cũng được kiểm tra lại khi bấm **Tiếp tục**, không cần dịch lại nếu ngữ cảnh vẫn khớp. Các trường hợp thừa/thiếu ID khác vẫn bị từ chối.

Một mô tả chưa rõ như `the red hair boy` chỉ nhận mã tạm `TEMP_*`, không tạo ngay hồ sơ nhân vật. Sau khi nhận kịch bản toàn chương, app chỉ gọi đối chiếu nếu có mã tạm. Chương không có `TEMP_*` bỏ qua lượt AI này. Mô tả được xác nhận là Sudou sẽ trở thành biệt danh của Sudou và dùng lại ở chương sau hoặc tập sau. Chỉ cá nhân có tên riêng và bằng chứng lặp lại mới được tạo thành nhân vật chính thức.

`SYS_NARRATOR`, `SYS_CROWD`, `SYS_EXTRA_MALE`, `SYS_EXTRA_FEMALE` là vai cố định do code quản lý, không phải hồ sơ nhân vật. Nhóm như `Ike and friends`, `noisy crowd`, `students` dùng vai đám đông. Response mới có mã/ID lạ hoặc tham chiếu sai loại bị từ chối, không đoán người nói. ID hỏng trong dữ liệu cũ vẫn dùng vai phụ an toàn và để cảnh báo **kiểm tra danh tính** trong bảng đoạn. Đưa chuột lên vai để xem ID, POV và cảm xúc, hoặc lên cờ cảnh báo để đọc chi tiết.

Trong **Hồ sơ**, vẫn có thể xem trích đoạn rồi gộp hai hồ sơ hoặc giữ riêng. Gộp thủ công cập nhật ID người nói, POV, biệt danh và phân vai; hãy kiểm tra kỹ khi hai người cùng họ. Vai, bản dịch sửa tay và giọng đã lưu được giữ khi tiếp tục hoặc chạy lại một chương. Chạy lại từ đầu một tập hay toàn phase 1 xóa kết quả trong phạm vi đã xác nhận. MP3 chịu ảnh hưởng cần tạo lại.

**Xưng hô theo người nghe.** App lưu riêng từng chiều, theo ngôn ngữ dịch. Ví dụ, Ayanokouji có thể xưng *tôi* với Suzune nhưng xưng *em* với cô Chabashira. Một lượt nói với nhóm, nói một mình hoặc chưa rõ người nghe không dùng quy ước của một cá nhân. Đây là từ ưu tiên khi cần đại từ, không phải lệnh chèn đại từ vào mọi câu.

Quy tắc xưng hô đã lưu, thuật ngữ và dữ kiện liên quan được gửi trong lượt dịch và phân đoạn. Bạn có thể sửa ngoại lệ theo cảnh hoặc mốc truyện và xuất/nhập mặc định sang tập khác. Sau khi đổi quy tắc, chạy lại bản dịch bị đánh dấu cũ; bản dịch sửa tay không bị ghi đè.

Trong Quick, bật **Duyệt xưng hô đã lưu trước khi dịch** để xem quy tắc trước lượt dịch và phân đoạn đầu tiên. Sau khi có kịch bản, có thể sửa người nghe hoặc quy tắc rồi chạy lại phần bị đánh dấu cũ trước khi duyệt bản dịch.

Trong **Cài đặt → Kết nối AI**, bật hoặc tắt **Bật streaming** cho model đang dùng. Lựa chọn áp dụng cho cả **Thử kết nối** và các lượt chạy sau khi lưu, được giữ theo dự án và làm mặc định cho dự án Quick mới. Khi bật, app yêu cầu phản hồi từng phần qua SSE; khi tắt, app yêu cầu phản hồi JSON thông thường. Dự án chưa lưu lựa chọn này vẫn bật mặc định với `9router.sondoan.dev`, tắt với máy chủ khác. App chấp nhận `[DONE]` hoặc kết nối đóng sau `finish_reason: "stop"`, rồi kiểm tra đủ JSON trước khi lưu.

Chọn **Cài đặt → Kết nối AI → Mức reasoning** để đặt `low`, `medium` hoặc `high`, mặc định `medium`. App gửi mức đã chọn bằng `reasoning_effort` cho các request chat, gồm cả **Thử kết nối**; model và máy chủ cần hỗ trợ tham số này. Mức cao hơn có thể dùng nhiều token và thời gian hơn. Bấm **Lưu** để áp dụng theo dự án và ghi nhớ cho dự án Quick mới; **Hủy** giữ cấu hình cũ.

Đổi model, máy chủ, chế độ JSON hoặc streaming không làm mất bản pre-scan còn hợp lệ của phiên bản dự án đang mở, kể cả bản đã lưu từ phiên bản trước. Khi tiếp tục, app dùng model mới cho các yêu cầu còn dở; bản đang sửa trích dẫn vẫn chỉ gửi phần cần sửa. Nguồn thay đổi, tạo phiên bản dự án mới hoặc chọn **Chạy lại toàn phase 1** vẫn cần quét lại. Gửi dữ liệu đến máy chủ mới vẫn cần cấp quyền.

Với streaming, app giới hạn riêng nội dung kết quả và dữ liệu truyền qua SSE. Các gói `reasoning_content` và thông tin bao ngoài không chiếm giới hạn 16 MiB của nội dung kết quả. Phản hồi vẫn bị chặn nếu vượt giới hạn truyền dữ liệu hoặc nội dung thực sự quá lớn; app không tự gửi lại lỗi này.

Mỗi request chat gửi `max_tokens: 131072` để yêu cầu tối đa 131.072 token đầu ra, tương đương 128k. Giới hạn thực tế còn phụ thuộc model và máy chủ; máy chủ có thể từ chối mức này. Nếu vẫn trả `finish_reason: "length"`, app từ chối kết quả bị cắt và dừng ngay, không tự gửi lại cùng nội dung. Cần đổi model/máy chủ hoặc giảm phạm vi đầu ra trước khi chủ động chạy lại.

Lỗi kết nối trước khi gửi được tự thử lại tối đa 3 lần sau lần đầu, chờ 1 giây giữa các lượt. Nếu yêu cầu đã gửi mà hết thời gian chờ hoặc kết nối bị ngắt, app dừng và yêu cầu xác nhận trước khi gửi lại vì máy chủ có thể đã tính phí. Quy tắc này áp dụng cho mọi máy chủ, cả Quick và GOAL. Lỗi HTTP không tự thử lại; lỗi dữ liệu dùng quy tắc kiểm tra đầu ra riêng bên dưới. Đóng và ngắt chờ AI sẽ hủy cả các lượt thử lại.

Với 9router, app gửi cấu trúc JSON cần trả ngay trong hướng dẫn cho model, kể cả ở chế độ `json_schema`. App bỏ khung Markdown bao ngoài trước khi đọc JSON; dữ liệu sai cấu trúc vẫn bị từ chối.

Với pipeline kịch bản, JSON sai cú pháp được sửa từ chính phản hồi đã nhận, không gửi lại chương nguồn. App chỉ chấp nhận sửa cú pháp nếu giữ nguyên chuỗi và giá trị đã có, gồm toàn bộ bản dịch. Với JSON đọc được nhưng sai trường hoặc ID, app gửi các trường được phép sửa, bảng mã nhân vật và tối đa bốn trích đoạn nguồn ngắn; không gửi lại toàn chương hoặc cho sửa bản dịch. Bản sửa vẫn phải qua kiểm tra đầy đủ schema, ID, POV, bằng chứng và độ phủ câu trước khi lưu. Kết quả cần sửa và số lượt được lưu để tiếp tục sau khi tạm dừng, mở lại hoặc đổi model; yêu cầu chưa rõ đã xử lý vẫn cần xác nhận. Tổng lượt tạo mới và sửa tự động giới hạn 4 lượt, mỗi lượt có thể tính phí. Phản hồi bị cắt hoặc lỗi không thể sửa an toàn sẽ dừng trước TTS, không tự tạo lại toàn chương. Nhật ký tiến trình ghi riêng thời gian kiểm tra dữ liệu và lưu kịch bản.

Loại người nghe `character` phải đi cùng ID cá nhân; `group`, `self`, `unknown` phải để ID `null`. App chuẩn hóa `group` đi cùng đúng mã đám đông và `self` đi cùng đúng ID người nói về `null`, không gọi AI. Các cặp mâu thuẫn khác vẫn cần sửa riêng dựa trên nguồn; app không tự bỏ ID cá nhân hoặc sửa bản dịch. Lượt phân đoạn và lượt dịch có kết quả, trạng thái chưa rõ và số lần sửa riêng; bản dịch thiếu/sai ID không thuộc trường hợp đủ ID câu nguồn sẽ dừng, không tự phân đoạn hoặc dịch lại toàn chương.

Khi pre-scan báo trích dẫn không khớp nguyên văn hoặc thiếu bằng chứng cho tên/bí danh, app giữ kết quả quét và chỉ yêu cầu AI sửa hoặc bổ sung căn cứ với trích đoạn nguồn có giới hạn, không gửi lại toàn chương hay toàn tập. Bằng chứng hợp lệ và các bản sửa đã kiểm tra được giữ cho lượt tiếp theo; tên, bí danh, dữ liệu nhân vật và POV không được sửa theo phản hồi này. App kiểm tra lại trích dẫn và toàn bộ kết quả trước khi lưu; không tìm được căn cứ đúng thì dừng. Tạm dừng rồi mở lại vẫn tiếp tục sửa căn cứ; **Chạy lại toàn phase 1** bỏ bản đang sửa để quét lại toàn tập. Lượt quét và các lượt sửa tự động dùng chung giới hạn 4 lượt gửi, mỗi lượt có thể tính phí.

POV ngôi một chưa rõ danh tính được giữ là ngôi một với ID `null`, không phải lỗi và không tự đổi thành ngôi ba. Trước khi phân tích các chương song song, app đối chiếu các POV còn thiếu với bảng nhân vật đã hợp nhất và trích đoạn xuyên chương. Chỉ POV chưa xác định được phép cập nhật; bằng chứng phải khớp nguồn, không suy ra cùng người kể chỉ vì các chương liền nhau hoặc chỉ có một tên trong danh bạ. Nếu vẫn chưa đủ căn cứ, app giữ ID `null`, dùng vai người kể chung cho lời kể/tự nghĩ và ghi cảnh báo để duyệt. Lời thoại vẫn giữ người nói riêng. Không tạo nhân vật hay gán giới tính để lấp chỗ trống. Lượt đối chiếu dùng chung giới hạn gửi của pre-scan; bản đã nhận được giữ khi tạm dừng hoặc mở lại.

Đề xuất giọng từ danh mục cũng giới hạn 4 lượt cho mỗi yêu cầu. GOAL thử lại lỗi JSON và danh sách vai/giọng không hợp lệ; Quick chỉ thử lại lỗi schema. Hết lượt, app báo lỗi và giữ các giọng đã lưu.

Quick và GOAL không tự chạy khi thêm EPUB/PDF, nhập truyện, sửa danh sách chương, lưu cài đặt hoặc mở/chuyển dự án. Bấm **Tiếp tục** hoặc **Chạy** để bắt đầu. Với dự án thủ công, GOAL cho phép xử lý hết các chương được chọn mà không cần duyệt mẫu trước. Với luồng EPUB/PDF tiếng Việt, Quick và GOAL đều dừng sau từng phase để bạn duyệt giọng, bản dịch rồi audio; chỉ nút duyệt ghi rõ chạy bước tiếp theo mới chuyển phase. Cần cấu hình và cấp quyền máy chủ trước; luồng tạo MP3 cần TTS hoạt động.

Trước khi gọi TTS, app kiểm tra lại toàn bộ kịch bản và bản dịch. Dải nguồn thiếu, bản dịch thiếu/cũ hoặc yêu cầu đối chiếu chưa xong sẽ chặn tạo audio. Không gọi AI trong bước render để âm thầm sửa người nói hoặc phát sinh phí.

**Tạm dừng** giữ các yêu cầu AI đang chờ để nhận kết quả. Kết quả hợp lệ đã nhận, kể cả phân vai giọng đọc, được lưu trước khi dừng. Nếu muốn thoát ngay khi đang chờ phản hồi AI, bấm **×** và xác nhận đóng. App ngắt chờ, lưu tiến độ rồi nhả khóa dự án. Đoạn đã gửi nhưng chưa có kết quả cần xác nhận trước khi gửi lại.

Mở **Công cụ → Xem tệp log lỗi…** để đọc `chat-errors.jsonl` cạnh `project.db`. Mỗi lượt lỗi của pre-scan, kịch bản và phân vai được ghi riêng, kể cả lỗi schema trước một lượt thử lại thành công. `validation_path` ghi vị trí trường lỗi khi xác định được, không chứa nội dung truyện. Nếu có nội dung HTTP trả về, `response_file` trỏ tới tệp riêng trong `error-responses/`, gồm cả lỗi phân vai và thiết kế giọng không gắn với một chương. App giữ tối đa 1 MiB đầu dữ liệu HTTP; `response_truncated` cho biết bản ghi bị cắt. Nếu đã nhận được nội dung kết quả nhưng bản HTTP bị cắt, `response_content_file` lưu riêng toàn bộ nội dung kết quả đã nhận để phần suy luận/SSE không che mất JSON cần kiểm tra. Tệp có thể chứa nguyên văn truyện hoặc chi tiết nội bộ của máy chủ. Kiểm tra trước khi chia sẻ; có thể xóa thư mục này mà không ảnh hưởng tiến trình. Không lưu request hoặc header; không tạo tệp cho lần thành công, lỗi cũ hay lỗi không có nội dung trả về.

Lỗi nội dung kịch bản và pre-scan có thêm `validation_code` và lý do cố định như `coverage`, `temp_identity`, `pov`, `addressee`, `identity`, `alias`, `evidence`. Metadata này không chứa prompt, trích dẫn truyện hay giá trị ID gây lỗi; tệp response gốc vẫn cần kiểm tra trước khi chia sẻ.

## Điều hướng trong giao diện studio

- **Thư viện:** tìm theo tên hoặc đường dẫn; chọn dự án rồi bấm mở, nhấp đúp hoặc Enter. Bộ lọc không xóa dự án.
- **Ngữ cảnh:** tập đang xem, phiên bản toàn dự án và bản đọc là các lựa chọn riêng. Đổi chương để đọc không đổi phạm vi của worker đang chạy.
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

Trong **Cài đặt → Whitelist giọng**, chọn engine và bản đọc, nạp danh mục rồi tích những giọng được phép dùng và bấm **Lưu**. **Hủy** bỏ các thay đổi chưa lưu. Danh sách lưu riêng theo dự án, engine và ngôn ngữ; cần mở dự án trước khi chỉnh whitelist. Tab **Phân vai** có nút **Whitelist giọng…** mở thẳng mục này. Bỏ chọn hết nghĩa là không cho phép gán thêm giọng. **Tự gán giọng**, **AI đề xuất giọng**, Quick và GOAL chỉ chọn giọng trong whitelist; các phân vai đã lưu vẫn được giữ nguyên. Bật **Cho phép dùng chung giọng khi thiếu** nếu muốn nhiều vai dùng cùng giọng khi danh sách đã chọn không đủ. Nếu tắt, app báo thiếu giọng thay vì tự dùng lặp hoặc lấy ngoài danh sách.

**AI đề xuất giọng** nhận tên, ngôn ngữ và mô tả từng giọng trong whitelist, kèm giới tính/đặc điểm nhân vật và một số câu thoại mẫu. Mô tả giọng có thể ghi giới tính, độ tuổi, chất giọng và vùng giọng từ hồ sơ nguồn; app không tự nghe WAV để xác nhận các đặc điểm này. Thông tin thiếu hoặc mâu thuẫn được xem là chưa rõ, không đoán theo tên. **Tự gán giọng** chỉ phân bổ giọng còn dùng được và cân bằng lượt dùng khi cho phép dùng chung; không ghép theo mô tả nhân vật. Phân vai đã lưu vẫn được giữ nguyên.

Khi chọn một vai hoặc đổi giọng trong bảng **Phân vai**, khung **Giọng OmniVoice đang chọn** hiển thị mô tả giọng đã lưu và lời câu mẫu. Với thư viện ElevenLabs đã nhập, mô tả gồm nhãn và mô tả từ hồ sơ nguồn. Bấm **Nghe WAV mẫu** để phát đúng WAV đã lưu, không nạp model hoặc tổng hợp lại. Giọng cũ chưa lưu mô tả hoặc mẫu WAV tự nhập không có thông tin bổ sung vẫn nghe được; app báo rõ khi không có mô tả, không tự gọi AI để đoán lại.

OmniVoice không có bộ preset đặt tên sẵn đi kèm model. Dùng **Thêm giọng OmniVoice…** để chuẩn bị preset trước khi chạy sách: nhập mô tả như `female, middle-aged, low pitch` hoặc WAV dài 1–20 giây cùng lời đúng như bản thu. Nghe duyệt mẫu rồi giữ giọng đó trong thư viện để dùng lại qua các sách và chương. Bảng danh mục cho nghe thử WAV đã lưu mà không tạo lại. Quick và GOAL chỉ dùng thư viện có sẵn, không tự sinh giọng mới. Nếu thư viện trống, app yêu cầu chuẩn bị giọng trước.

Để dùng nhiều cảm xúc cho cùng một nhân vật, nhập giọng nền bằng **Thêm giọng OmniVoice… → Dùng WAV mẫu**, rồi gán giọng đó cho nhân vật. Chọn giọng nền trong **Phân vai** và bấm **Thêm mẫu cảm xúc…** để nhập lần lượt `neutral`, `angry`, `sad`, `happy`, mỗi mẫu kèm lời chép đúng bản thu. Nên dùng đoạn 5–10 giây, chỉ một người nói, không nhạc và không chồng giọng. Tất cả mẫu của một giọng phải là cùng người nói và bạn phải có quyền sử dụng; app không tự tải YouTube, podcast hay phim và không xác minh danh tính người nói.

Khi tạo audio, chỉ lời thoại chọn mẫu theo `emotion` đã lưu trong kịch bản; người dẫn chuyện và độc thoại nội tâm giữ giọng đã gán. Nếu chưa có cảm xúc tương ứng, app báo trong nhật ký rồi dùng mẫu `neutral`, nếu chưa có `neutral` thì dùng giọng nền. Mẫu cảm xúc được lưu riêng, không thay WAV nền hay giọng đã gán. Chạy tạo audio lại để áp dụng mẫu mới; cache phân biệt từng mẫu nên không nhầm WAV giữa các cảm xúc. Kịch bản cũ giữ nhãn đã lưu, không tự gọi lại LLM. Chọn mẫu có diễn xuất có thể giúp chuyển sắc thái, nhưng không bảo đảm model diễn đúng mức hoặc giữ giọng tuyệt đối.

Tác vụ chọn cảm xúc chạy tự động trong worker tạo audio, không mở hộp thoại và không thêm bước duyệt. Nhật ký từng chương ghi số đoạn khớp mẫu, dùng neutral hoặc dùng giọng gốc. Nút nhập mẫu chỉ là tùy chọn; thiếu mẫu không chặn xuất audio. OmniVoice hiện cài không hỗ trợ lệnh tạo mẫu `angry`, `sad`, `happy`; app không tự sinh mẫu rồi gắn nhãn cảm xúc không được model hỗ trợ.

Bản đóng gói hiện tại là `dist/FluentUI/StoryAudiobook.exe`, có cấu hình clone tự nhiên, **Mức reasoning**, **Whitelist giọng** và gửi mô tả giọng khi AI đề xuất phân vai. App tự điền và ghi nhớ cấu hình riêng cho từng engine. Tên EXE không chọn engine. Để dùng OmniVoice, chọn engine trong **Cài đặt** rồi lưu. Nếu đang ở giao diện Quick và muốn đổi sang **Bản gốc**, bật điều khiển thủ công để hiện lựa chọn bản đọc.

Giọng OmniVoice nằm trong `omnivoice-voices/` cạnh các thư mục dự án của thư viện mặc định (`Documents/StoryAudiobook`). Sao lưu thư mục này cùng dự án nếu muốn tạo thêm audio trên máy khác. Các WAV mẫu dùng ở máy, không gửi lên chat; nếu bật AI đề xuất giọng, máy chủ nhận tên, ngôn ngữ, mô tả giọng và thông tin phân vai, đặc điểm nhân vật, câu thoại mẫu cần cho đề xuất.

Mã ngôn ngữ chung như `en` cho phép cả giọng `en-US` và `en-GB`. Nếu chọn `en-US` cho bản đọc, app không cho chọn hoặc đề xuất giọng khai báo `en-GB`. Nút nghe mẫu trong **Cài đặt** ưu tiên ngôn ngữ gốc rồi đến ngôn ngữ đích. Nếu model không hỗ trợ cả hai, app báo lỗi thay vì đọc mẫu bằng ngôn ngữ khác.

App nạp một engine tại một thời điểm. Khi bản gốc và bản dịch dùng hai engine khác nhau, đổi engine trong **Cài đặt** rồi nạp danh mục cho bản đọc tương ứng. Không cần đổi lại engine để phát MP3 đã có.

Khi tạo audio, OmniVoice gom các clip chưa có WAV theo độ dài văn bản và xử lý tối đa 8 clip mỗi batch. App vẫn ghép đúng thứ tự truyện, giữ giọng và khoảng nghỉ, dùng lại cache cũ. Tạm dừng sẽ chờ batch hiện tại kết thúc. Batch lớn dùng thêm VRAM, nhất là khi các câu dài.

OmniVoice giữ nguyên âm nhỏ ở đầu/cuối, không dùng bước cắt im lặng và fade của model vì có thể làm cụt âm cuối. WAV sinh bằng cấu hình cũ không được dùng lại; tạo audio lại để thay MP3 bị lỗi. App giữ nguyên giọng đã gán và không xóa WAV hay MP3 cũ trước khi xuất thành công.

Với OmniVoice, app giữ khoảng nghỉ tự nhiên trong mẫu tham chiếu, tắt `denoise` và dùng `guidance_scale=2.3` khi đọc thử hoặc tạo audio đơn/batch. Cấu hình này dành cho mẫu giọng sạch; độ giống giọng và cảm xúc vẫn cần nghe đánh giá. Giọng và phân vai đã lưu được giữ nguyên. MP3 đã xuất không tự thay đổi; chọn chạy lại bước audio để áp dụng cấu hình mới.

Đồng hồ **Thời gian** ở thanh trạng thái đo lần xử lý hiện tại, gồm cả nạp model và xuất file. Đồng hồ giữ kết quả khi xong, tạm dừng hoặc lỗi; lần chạy tiếp theo tính lại từ đầu. Thời gian cuối cũng có trong nhật ký tiến trình.

Khi hoàn tất phase audio, app chỉ giữ một MP3 cho phạm vi đã chạy: theo tập là `audio/vi/tap-0001.mp3`, cả bộ là `audio/vi/toan-bo.mp3`. MP3 chương được xóa sau khi ghép và kiểm tra thành công; clip WAV được dọn sau khi xuất MP3 chương. Nếu tạm dừng hoặc lỗi, app giữ phần đã làm để tiếp tục và không xóa file cuối cũ. Bảng xuất và nút phát mở file ghép. Đổi giọng hoặc nội dung vẫn được, nhưng có thể phải tổng hợp lại cả phạm vi vì không còn cache clip và MP3 chương sau khi hoàn tất.

## Thao tác theo chương trong trình chỉnh sửa

1. Tạo dự án, rồi mở **Công cụ → Nhập truyện…** để nhập TXT Unicode, EPUB không DRM hoặc PDF có lớp văn bản. Kiểm tra thứ tự và phần được chọn trước khi phân tích. App giữ một bản sao file gốc trong `source/`.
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

Cài các công cụ kiểm tra bằng `.venv\Scripts\python -m pip install -e ".[dev]"`. Trong VS Code, chọn interpreter `.venv\Scripts\python.exe` để Pylance dùng đúng các thư viện của app. Các engine TTS được nạp động trong worker bằng Python riêng đã cấu hình cho từng engine; không cần cài PyTorch hoặc các engine vào `.venv` của app chỉ để kiểm tra kiểu.

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check src tests
.venv\Scripts\python -m mypy src
.venv\Scripts\python -m pyright --pythonpath .venv\Scripts\python.exe src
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
