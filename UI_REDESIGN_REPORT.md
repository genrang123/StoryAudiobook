# Báo cáo thiết kế lại giao diện StoryAudiobook

## Trạng thái bàn giao

Bản thiết kế lại đã được triển khai trong mã nguồn PySide6 và Fluent Widgets. Sau đợt redesign, EXE gốc tại `dist/FluentUI/StoryAudiobook.exe` đã được build lại bằng `packaging/story_audiobook.spec`. Phần cuối báo cáo ghi kết quả kiểm tra bản đóng gói; các ảnh và kết quả test mã nguồn bên dưới vẫn là bằng chứng riêng.

Đã mở ứng dụng và chụp giao diện thật bằng dự án tạm. Các ảnh không chứng minh AI hoặc TTS đã chạy thành công. Lần kiểm tra này không gọi dịch vụ AI, không nạp model TTS thật, không thay credential và không sửa dự án của người dùng.

Kiểm tra riêng các nhóm UI liên quan đều thoát mã 0. Một lần chạy chung báo 26 test đạt nhưng tiến trình gặp access violation lúc teardown. Chưa xác định nguyên nhân native, vì vậy không coi lần chạy chung đó là thành công hoặc tuyên bố nghiệm thu đầy đủ trên mọi cấu hình Windows.

## Tệp thay đổi

Các đường dẫn dưới đây tương đối với thư mục `StoryAudiobook/`.

| Tệp | Thay đổi |
| --- | --- |
| `src/story_audiobook/design.py` | Module dùng chung cho palette, QSS, font, trạng thái điều khiển, bảng, tiêu đề và ô tìm kiếm. |
| `src/story_audiobook/app.py` | Application shell, thư viện, ngữ cảnh dự án, điều hướng workspace, phase, đọc và sửa, hồ sơ, phân vai, đầu ra, cài đặt và các dialog thuộc cửa sổ chính. |
| `src/story_audiobook/address_editor.py` | Bố cục hội thoại, người nghe, quy tắc, hàng đợi sai lệch và các bộ lọc. |
| `src/story_audiobook/run_ui.py` | Kích thước và bố cục cửa sổ quản lý lần chạy, dùng phong cách chung của ứng dụng. |
| `src/story_audiobook/usage_dialog.py` | Bảng thống kê token và tìm kiếm theo loại yêu cầu, dùng các thành phần chung. |
| `tests/test_studio_ui.py` | Kiểm tra hành vi của shell mới, bộ lọc, lưu thủ công, phân vai, đầu ra và Activity. |
| `tests/test_address_editor.py` | Kiểm tra phần nhập quy tắc theo ngữ cảnh, giữ giá trị khi đổi phạm vi và kiểu người nghe. |
| `tests/test_goal_ui.py` | Điều chỉnh điều hướng tới mục Tự động hóa trong cửa sổ cài đặt mới. |
| `tests/test_quick_identity.py` | Dùng bộ chọn giọng cho vai đang chọn thay cho ô chọn ở từng dòng. |
| `tests/test_live_browse.py` | Kiểm tra dữ liệu và trạng thái xử lý thay vì phụ thuộc bảng đoạn luôn mở. |
| `tests/test_series_ui.py` | Điều chỉnh assertion của bố cục cũ, giữ kiểm tra dự án và tập. |
| `README.md` | Hướng dẫn điều hướng studio và phân biệt mã nguồn mới với EXE hiện có. |
| `decisions.tsv` | Ghi quyết định thiết kế, kết quả kiểm tra và giới hạn. |
| `UI_REDESIGN_REPORT.md` | Báo cáo này. |
| `build/ui-redesign/*.png` | Ảnh giao diện thật của các workspace, trạng thái và mức scale được thử. |

Không đổi `pyproject.toml`, schema database, worker phân tích/dịch/TTS, model hoặc định dạng đầu ra trong đợt redesign. Script chụp ảnh dùng một lần đã được loại bỏ sau kiểm chứng; giữ lại ảnh.

## Thành phần chung và phần trùng lặp đã bỏ

`design.py` dùng các thành phần sau:

- `apply_design()` áp dụng theme tối, palette và stylesheet dùng chung một lần cho `QApplication`.
- `style_table()` thống nhất mật độ dòng, header và cuộn bảng, không thay chính sách độ rộng cột riêng của từng màn hình.
- `search_field()` tạo ô lọc có nút xóa và tên phục vụ trợ năng.
- `heading()` tạo tiêu đề ngắn, mô tả có xuống dòng khi cần.
- `filter_table()` lọc bằng trạng thái ẩn dòng, không sắp xếp lại hoặc thay định danh dữ liệu.

Bỏ việc tạo một bộ chọn giọng nặng ở từng dòng phân vai. Bảng nay hiển thị dữ liệu, còn một bộ chọn và nút lưu phục vụ vai đang chọn. Các màn hình dùng chung cách trình bày bảng, ô tìm kiếm, tiêu đề và màu trạng thái thay vì lặp lại phần cấu hình đó ở từng nơi.

Không thêm framework UI, lớp dịch vụ mới hoặc dependency. Các handler và lớp dữ liệu hiện có vẫn sở hữu nghiệp vụ.

## Hệ thống thị giác

Giao diện dùng nền tối cố định, Segoe UI, chữ điều khiển chuẩn 13 px và điểm nhấn tím `#7775E7`. Bảng và nút có mật độ gọn; màu tím dành cho lựa chọn, focus và thao tác chính. Màu cảnh báo, lỗi và thành công đi cùng chữ trạng thái, không thay thế nội dung trạng thái.

QSS và palette chung bao phủ bảng, biểu mẫu, menu, dropdown, dialog và hộp thông báo Qt. File picker vẫn là dialog hệ điều hành, không được thay bằng một trình chọn tệp tự viết. Disabled, hover và focus có trạng thái riêng. Không thêm gradient, waveform, chỉ số giả hoặc biểu đồ trang trí.

## Application shell, thư viện và ngữ cảnh

- Điều hướng trái gồm Đọc và sửa, Hồ sơ, Phân vai, Xuất và nghe. Tập và lần chạy nằm cùng vùng ngữ cảnh dự án nhưng vẫn là các lựa chọn riêng.
- Chapter Explorer có tìm kiếm và số chương còn hiển thị. Lọc không xóa chương hoặc đổi phạm vi của worker đang chạy.
- Thư viện tìm theo tên và đường dẫn. Mở bằng nút, nhấp đúp hoặc Enter. Khi lựa chọn bị lọc ẩn, nút thao tác không tiếp tục nhắm vào mục bị ẩn.
- Thông tin workspace cập nhật theo chương và bản đọc đang xem. Không dùng chương đang xem để diễn giải lại phạm vi worker đã khởi chạy.
- Nhật ký tiến trình có thể mở, thu và đổi chiều cao. Thu bảng không xóa log hoặc dừng tác vụ.
- Đã sửa phần điều hướng làm khuất mục Xuất và nghe và chiều cao nút Activity bị cắt ở thanh trạng thái.

## Phase và duyệt kết quả

Thanh phase phân biệt bước đang xem, bước đang chạy, trạng thái xử lý và trạng thái chờ duyệt. Nút mở kết quả để xem không đồng nghĩa với phê duyệt. Duyệt và chạy bước tiếp theo vẫn là thao tác riêng theo điều kiện của workflow hiện có.

Giữ lệnh chạy lại chương đang chọn, chạy lại toàn phase và tạm dừng. Các điều kiện khóa khi đang bận, thiếu dữ liệu hoặc chưa được duyệt vẫn áp dụng. Không thêm cơ chế tự duyệt, tự gửi lại yêu cầu không rõ kết quả hoặc tự bỏ qua bước duyệt.

## Đọc và sửa

Hai khung phía trên chỉ cho đọc nguyên văn chương và bản dịch đoạn đang chọn. Giữ nguồn văn bản và offset dùng để tô đoạn. Bảng Đoạn và người nói mở khi cần, có tìm kiếm và bộ lọc. Sửa bản dịch dùng ô riêng và nút lưu rõ ràng.

Bộ lọc đoạn chuyển lựa chọn sang dòng còn hiển thị. Nếu không có kết quả, không còn đoạn đích và nút lưu bị khóa. Điều này ngăn lưu người nói hoặc bản dịch vào một dòng đã bị ẩn.

## Hồ sơ

Tách ba điểm đến Nhân vật, Thuật ngữ và Dữ kiện thay vì trình bày chung một bảng lớn. Giữ định danh nhân vật, alias, hướng gộp, đề xuất chưa xác nhận và điều hướng tới trích dẫn nguồn.

Thuật ngữ vẫn cần bấm lưu. Bộ lọc không loại những dòng đang ẩn khỏi dữ liệu được lưu. Không tự gộp nhân vật, đổi mức tin cậy của dữ kiện hoặc ghi thêm thông tin không có trong dự án.

## Phân vai

- Có chế độ theo nhân vật và nhóm theo giọng.
- Vai hệ thống Người kể và Chưa xác định vẫn được giữ.
- Dùng một bộ chọn cho vai đang chọn, với lưu và khóa tường minh.
- Phân biệt đang nạp, nạp thành công, thiếu danh mục và nạp thất bại. Lỗi nạp không xóa giọng đã lưu.
- Bộ lọc không để nút lưu nhắm vào vai bị ẩn. Không có kết quả thì khóa bộ chọn, lưu và nghe mẫu liên quan.
- Giữ metadata OmniVoice và hành vi mở WAV mẫu đã lưu. Thao tác xem không tự tổng hợp lại giọng.

## Xuất và nghe

Bảng đầu ra trình bày trạng thái theo chương và bản đọc, phân biệt trạng thái xử lý với tệp thực sự có trên đĩa. Đường dẫn dài không còn chiếm toàn bộ nội dung chính; thao tác mở và phát dùng đúng đầu ra đang chọn.

Giữ mở MP3 bằng ứng dụng phát ngoài, mở thư mục audio, mở bản dịch đã có, xuất hồ sơ Markdown và xuất bản dịch TXT. Không thêm trình phát nhúng giả, waveform hoặc định dạng xuất chưa được hỗ trợ.

## Xưng hô và Người nghe

Bố cục tách phần danh sách và phần kiểm tra bằng splitter. Có các điểm đến cho hội thoại, sai lệch và quy tắc, cùng ô lọc riêng. Các cột nội dung được dành thêm chỗ đọc và có thể đổi độ rộng.

Phần nhập quy tắc mở khi cần. Điều khiển nhân vật, cảnh và mốc văn bản hiện theo kiểu người nghe hoặc phạm vi đang chọn, nhưng giữ giá trị khi tạm ẩn. Lưu người nghe, lưu quy tắc, lưu bản dịch tay, xác nhận giữ bản dịch, Để sau và Hoàn tất vẫn là các hành động riêng.

Giữ nghĩa của phạm vi, duyệt quy tắc, nhập mặc định, xuất quy tắc đã duyệt và lựa chọn ghi đè. Không tự xác nhận quy tắc hoặc ghi đè bản dịch.

## Cài đặt và cửa sổ phụ

Cài đặt có năm mục Kết nối AI, Giọng đọc offline, Ngôn ngữ, Tự động hóa và Chi phí. Chuyển mục giữ các giá trị đang nhập. Lưu và Hủy không đổi nghĩa.

Giữ cấu hình riêng từng engine, cơ chế tự điền đường dẫn hiện có, chọn Python/model/cache/thiết bị và thao tác nghe mẫu. Credential tiếp tục dùng cơ chế Windows Credential Manager hiện có; không lưu key vào dự án hoặc ảnh kiểm tra. Đơn giá vẫn trên 1.000 token và dùng đơn vị tiền người dùng nhập, không gán thêm loại tiền.

Các cửa sổ tạo dự án, nhập truyện, gộp nhân vật, đề xuất, quản lý lần chạy và thống kê token dùng ngôn ngữ thị giác chung. Thống kê token có lọc theo loại yêu cầu. Không thay nội dung xác nhận hoặc bỏ validation để làm dialog gọn hơn.

## Quyết định kỹ thuật và hiệu năng

Giữ kiến trúc widget, signal và worker hiện có. Theme áp dụng một lần thay vì đặt lại toàn ứng dụng sau mỗi cập nhật. Bộ lọc ẩn dòng thay vì dựng lại bảng. Cache tra chương và đoạn theo ID phục vụ đồng bộ ngữ cảnh; xóa cache khi đổi dự án. Metadata bản dịch sửa tay được lấy theo nhóm thay vì truy vấn từng ô khi lọc.

Giảm số widget sống trong bảng phân vai bằng bộ chọn dùng chung. Giữ cách đo cột bảng đoạn một lần sau khi nạp chương, không quay lại cách đo sau mỗi ô vốn đã gây treo khi chuyển chương.

Đây là các thay đổi cấu trúc; chưa có số đo trước/sau cho redesign trên tiểu thuyết lớn. Không dùng kết quả timing của lần sửa treo trước đó để tuyên bố mức tăng tốc cho đợt này.

## Kiểm tra đã thực hiện

Sau sửa mã nguồn cuối cùng, các nhóm dưới đây đã được chạy. Bốn nhóm dialog chạy trong tiến trình riêng để kiểm tra mã thoát, không chỉ dựa vào số assertion.

| Lệnh với `.venv/Scripts/python.exe` | Kết quả quan sát |
| --- | --- |
| `-m pytest -q tests/test_studio_ui.py` | 8 đạt, 7,26 giây, exit 0. |
| `-X faulthandler -m pytest -q tests/test_address_editor.py` | 6 đạt, 4,30 giây, exit 0. |
| `-X faulthandler -m pytest -q tests/test_tts_settings.py` | 7 đạt, 11,35 giây, exit 0. |
| `-X faulthandler -m pytest -q tests/test_run_ui.py` | 4 đạt, 7,11 giây, exit 0. |
| `-X faulthandler -m pytest -q tests/test_usage_dialog.py` | 1 đạt, 1,69 giây, exit 0. |

Lần chạy chung năm tệp trên báo `26 passed in 27.33s`, rồi thoát mã `-1073741819`, tương ứng access violation Windows. Chạy riêng đạt không chứng minh đã sửa lỗi teardown này. Nguyên nhân native chưa được xác định.

Đã mở UI thật với database tạm, quan sát và chụp các workspace. Bộ ảnh có trạng thái chờ duyệt và một worker kiểm tra cục bộ đang hoạt động; worker đó không gọi AI/TTS. Cấu hình máy dùng tệp tạm và không đọc credential thật. Lệnh mở URL được chặn trong script chụp, vì vậy ảnh không chứng minh MP3 đã phát qua trình phát ngoài.

Đã thử mức scale Qt 100%, 125%, 150%; cửa sổ đọc được yêu cầu các kích thước 1280×720, 1366×768, 1920×1080 và 2560×1440. Windows giới hạn chiều cao một số cửa sổ theo màn hình đang có. Ảnh mang tên kích thước lớn ghi kích thước yêu cầu, không bảo đảm kích thước vật lý đạt đủ. Dùng `QT_SCALE_FACTOR` không tương đương thử tất cả cấu hình DPI của Windows hoặc chuyển cửa sổ giữa nhiều màn hình.

## Ảnh chụp giao diện

Ảnh nằm trong [build/ui-redesign](build/ui-redesign/). Dữ liệu minh họa chỉ nằm trong dự án kiểm tra tạm, không được cài vào dữ liệu mặc định của app.

| Màn hình hoặc trạng thái | Ảnh |
| --- | --- |
| Thư viện | [100-library.png](build/ui-redesign/100-library.png) |
| Đọc và sửa | [100-reading.png](build/ui-redesign/100-reading.png) |
| Bảng đoạn mở | [100-reading-segments.png](build/ui-redesign/100-reading-segments.png) |
| Nhân vật | [100-characters.png](build/ui-redesign/100-characters.png) |
| Thuật ngữ | [100-glossary.png](build/ui-redesign/100-glossary.png) |
| Dữ kiện | [100-facts.png](build/ui-redesign/100-facts.png) |
| Phân vai theo nhân vật | [100-casting-character.png](build/ui-redesign/100-casting-character.png) |
| Phân vai theo giọng | [100-casting-voice.png](build/ui-redesign/100-casting-voice.png) |
| Xuất và nghe | [100-production.png](build/ui-redesign/100-production.png) |
| Hội thoại | [100-language-dialogue.png](build/ui-redesign/100-language-dialogue.png) |
| Sai lệch xưng hô | [100-language-discrepancies.png](build/ui-redesign/100-language-discrepancies.png) |
| Quản lý quy tắc | [100-language-rules.png](build/ui-redesign/100-language-rules.png) |
| Kết nối AI | [100-settings-ai.png](build/ui-redesign/100-settings-ai.png) |
| Giọng đọc offline | [100-settings-tts.png](build/ui-redesign/100-settings-tts.png) |
| Ngôn ngữ | [100-settings-language.png](build/ui-redesign/100-settings-language.png) |
| Tự động hóa | [100-settings-goal.png](build/ui-redesign/100-settings-goal.png) |
| Chi phí | [100-settings-cost.png](build/ui-redesign/100-settings-cost.png) |
| Chờ duyệt phase | [100-phase-approval.png](build/ui-redesign/100-phase-approval.png) |
| Worker kiểm tra cục bộ đang chạy | [100-active-processing.png](build/ui-redesign/100-active-processing.png) |
| Nhật ký mở rộng | [100-activity-expanded.png](build/ui-redesign/100-activity-expanded.png) |
| 125%, cửa sổ đọc nhỏ | [125-reading-1280x720.png](build/ui-redesign/125-reading-1280x720.png) |
| 150%, cửa sổ đọc nhỏ | [150-reading-1280x720.png](build/ui-redesign/150-reading-1280x720.png) |
| 150%, cài đặt gọn | [150-settings-compact.png](build/ui-redesign/150-settings-compact.png) |
| 150%, xưng hô gọn | [150-language-compact.png](build/ui-redesign/150-language-compact.png) |

Các ảnh còn lại trong thư mục ghi những kích thước yêu cầu và mức scale bổ sung. Tổng cộng 34 ảnh được giữ lại.

## Chức năng giữ nguyên và phần không đưa vào redesign

Giữ database và định dạng dự án, lần chạy và bản đọc; pipeline phân tích/dịch/TTS; cổng duyệt từng phase; retry theo chương hoặc toàn phase; pause/resume và GOAL; định danh và hướng gộp nhân vật; offset nguồn; lưu thủ công; quy tắc xưng hô; giọng đã lưu; import/export; credential và các phím tắt hiện có.

Không thêm autosave, tự gộp nhân vật, tự duyệt phase, tự duyệt quy tắc, ghi đè bản dịch không qua thao tác hiện có, tải model tự động, API/provider mới, đồng bộ đám mây, lịch sử nghiệp vụ mới, trình phát nhúng hoặc waveform. Các mục này cần thay đổi nghiệp vụ hoặc dữ liệu ngoài phạm vi UI.

## Giới hạn và vấn đề còn lại

- Access violation khi teardown lần chạy chung chưa có nguyên nhân được xác nhận. Các nhóm chạy riêng đạt nhưng chưa chứng minh ổn định toàn bộ vòng đời ứng dụng trong một tiến trình kiểm tra dài.
- Chưa chạy lại toàn bộ regression suite sau sửa mã nguồn cuối; các nhóm cuối và ảnh không thay cho nghiệm thu mọi thao tác trong brief.
- Chưa kiểm chứng AI thật, duyệt nội dung dịch, TTS thật, chất lượng giọng, phát MP3 qua loa hoặc nhập/thay/xóa key thật trong đợt này.
- Chưa benchmark tiểu thuyết hàng nghìn chương, Windows sạch, nhiều màn hình hoặc DPI hệ điều hành đầy đủ. Màn hình hiện tại không cho xác nhận mọi kích thước lớn.
- Bản EXE mới đã qua smoke-test thư viện và Cài đặt, chưa qua pipeline AI/TTS hoặc thử trên Windows sạch. Chỉ cập nhật EXE gốc, giữ nguyên bản sao OmniVoice.
- Chưa chạy lại lint/typecheck toàn dự án trong lượt bàn giao cuối này. Những kết quả không được ghi ở phần kiểm tra trên không được coi là đã đạt.

Không thay đổi model, credential, media hoặc dự án thật để hoàn tất kiểm chứng.

## Build EXE giao diện studio

Ngày 2026-11-29, chạy `.venv/Scripts/python.exe -m PyInstaller --noconfirm --distpath dist/FluentUI --workpath build/FluentUI packaging/story_audiobook.spec`. PyInstaller 6.22.3 hoàn tất với Python 3.12.10. Không đổi spec hoặc mã nguồn trong lần build này.

- Đầu ra: `dist/FluentUI/StoryAudiobook.exe`.
- Kích thước: 50.690.825 byte.
- SHA-256: `43afb094b82cf700f6e720e63f3a9c4f611b5d68e05d2b90e110bc05bf1790d6`.
- Giữ nguyên bản sao OmniVoice, model, credential và dự án hiện có.

Đã mở EXE từ thư mục làm việc khác, quan sát thư viện có theme studio mới và mở Cài đặt. Đã chuyển tới Giọng đọc offline, bấm Hủy rồi đóng ứng dụng. Hai scenario dùng thao tác Win32, gồm mở/đóng thư viện và mở/hủy Cài đặt, đều xác nhận tiến trình ứng dụng và bootloader thoát mã 0. Không mở hoặc sửa nội dung dự án, không bấm Lưu, không gọi AI/TTS.

Ảnh EXE: [thư viện](build/ui-redesign/exe-library.png) và [Giọng đọc offline](build/ui-redesign/exe-settings-tts.png).

Một lượt smoke trước đó dùng Windows UI Automation gặp timeout khi duyệt cửa sổ modal; sau khi đóng, tiến trình trả `0xC0000409`. Chưa xác định nguyên nhân. Hai lượt Win32 thoát mã 0 không chứng minh đã sửa lỗi này hoặc lỗi teardown của nhóm pytest đã ghi ở trên. Không có thay đổi mã nguồn nhằm che hoặc bỏ qua lỗi.

