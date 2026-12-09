# PR 1 · Phiên Fada và quyền Owner, Lead, Member

## Phạm vi và phiên bản

- Nhánh gốc cục bộ `main` tại `04cbf592a258025f60f700c3ac3d3a7d2c26aa01`, tạo trực tiếp từ ZIP Fada App và GoClaw Web Fada của bản xuất 09/12/2026.
- Binary staging tự báo commit `ed8578e504f5eeef098bc78423505b003d1ab634`, protocol 3. Image ID staging là `sha256:a28e154ed78ace6f14a028b48be91233eea2c44df4b60fadddda7d72049030e5`, trùng bản xuất. Không cần sửa gateway GoClaw.
- Staging dùng PostgreSQL, SQLite, cấu hình và credential thử nghiệm riêng. Các ca dưới đây không sửa production và không gọi nhà cung cấp AI.

## Quyền và dữ liệu

Owner quản lý tài khoản, quyền dự án và các đường dẫn quản trị GoClaw đã cấp. Lead quản lý công việc và xem báo cáo của dự án có quyền. Member làm công việc được giao và dùng tài nguyên riêng hoặc đã được chia sẻ trong đúng ngữ cảnh công việc. Quyền quản lý dự án được ủy quyền vẫn là quyền độc lập và chỉ áp dụng cho dự án tương ứng.

`access_policy.py` và `workspace.py` quản lý việc nâng cấp vai trò, kiểm tra phiên và nhật ký. Migration đổi `admin` thành `member`. Ở lần đầu, cấu hình `owners` trong `bootstrap-roles.json` xác định Owner. Cấu hình legacy dùng tài khoản `lead` bootstrap làm Owner nếu thiếu trường này. Các Lead khác giữ vai trò và quyền dự án đã lưu. Khởi động lại không cấp lại Owner hoặc phục hồi phiên cũ. Hệ thống cần ít nhất một Owner đang hoạt động.

`portal.py`, `native_api.py`, `task_pipeline.py` và `staff_board.py` áp dụng phạm vi ở đầu vào HTTP, báo cáo, chia sẻ theo dự án và WebSocket. Việc đổi vai trò và trạng thái được ghi giao dịch cùng audit, với người thực hiện, người bị tác động, giá trị trước/sau và thời điểm. Khóa, mở khóa, đổi vai trò hủy phiên, link mời, link đặt lại và trạng thái OAuth của tài khoản. Việc khóa giữ nguyên hồ sơ, quyền theo dự án và credential đang lưu. Thu hồi tài nguyên GoClaw của credential thuộc PR 2.

`gateway_access.py` và cấu hình Nginx đưa HTTP và WebSocket qua Portal. Các thao tác quản trị native dùng danh sách cho phép gồm thao tác với Agent, Skill, Provider, Channel và một số RPC quản trị liên quan. Portal xác định Owner từ cookie phiên và gọi gateway riêng bằng service identity `system`; header xác thực, danh tính và tenant từ trình duyệt không được chuyển tiếp. Route không được cấp bị từ chối, gồm CRUD API key, OAuth admin, cấu hình tổng quát và đọc phiên/chat riêng qua gateway. Việc mở thêm API native cần bổ sung quyền và ca kiểm thử tương ứng. Các route Fada cá nhân vẫn dùng cookie và quyền từng tài khoản.

Web Fada khởi tạo kết nối từ cookie hiện tại, bỏ form nhập gateway token và bỏ hydrate token cũ. Nút đăng xuất ở thanh trên thu hồi phiên phía máy chủ. Hạn thu hồi thiết kế là yêu cầu mới bị chặn ngay sau khi commit và WebSocket đang rảnh bị ngắt trong vòng 3 giây khi SQLite và scheduler đáp ứng bình thường. Các request đã được cấp quyền và đã gửi tới gateway có thể hoàn tất thao tác nội bộ. Portal kiểm tra lại quyền trước khi trả kết quả.

## Bảng nghiệm thu

| Ca và điểm vào | Kỳ vọng | Quan sát trên staging |
| --- | --- | --- |
| Migration SQLite legacy và chạy bootstrap lần hai | Owner được chọn đúng, Lead giữ quyền được cấp, `admin` thành Member, task cũ giữ nguyên | Đạt. Snapshot fixture có cả phiên Owner cũ, quyền theo dự án và bản nộp cũ. Phiên cũ của Owner bootstrap bị thu hồi. |
| Owner, Lead, A, B và khách chưa đăng nhập, UI Edge | Menu và dữ liệu đúng vai trò; khách về đăng nhập Fada | Đạt cả năm vai trò. Khách chuyển hướng thực tới `/join`. |
| Đường dẫn token, HTML, HTTP API, WebSocket, bộ nhớ trình duyệt | Không chuyển gateway token thật tới browser. Token cũ thử nghiệm bị xóa khỏi localStorage | Đạt trong các đường dẫn kiểm thử. `/goclaw/access` trả 410. Các yêu cầu trình duyệt không có Bearer và frame connect không mang token. |
| Owner cấp Lead, hạ Lead, khóa/mở khóa, HTTP | Thành công và ghi audit; phiên cũ hết quyền; giữ Owner cuối cùng | Đạt. Bốn sự kiện đối chiếu đúng actor/subject. Tự khóa Owner cuối trả 409. Lead thử nâng quyền trả 403. |
| Lead giao, Member nhận và nộp, Lead duyệt, HTTP | Hoạt động trong dự án được cấp; tạo ngoài phạm vi bị chặn và không có dữ liệu mới | Đạt. POST ngoài dự án trả 403 và số task ngoài phạm vi giữ nguyên. |
| Lead và Member truy cập task/tệp hoặc tài nguyên của B, HTTP | Chặn truy cập ngoài phạm vi, dữ liệu không thay đổi | Đạt. Task/tệp ngoài phạm vi trả 404. Agent/skill riêng trả 404 khi Lead và Member đọc/sửa. Đối chiếu hàng dữ liệu sau thử nghiệm. |
| Đọc lịch sử chat/phiên, WS và HTTP, Lead | Không nhận lịch sử riêng. Header hoặc params tự khai không thay quyền | Đạt. RPC `chat.history` trả `UNAUTHORIZED`; danh mục phiên/channels đặc quyền trả 403. Owner gọi danh sách Agent qua gateway thật thành công. |
| Hạ Lead và khóa A khi giữ socket đang mở | HTTP mất phiên, socket cũ đóng, handshake lại không được | Đạt. Quan sát hai socket rảnh đóng sau khoảng 0,980 giây và 0,968 giây tính từ khi đã kiểm tra HTTP bị từ chối. Kết nối lại bằng cookie cũ trả 403. |
| Rollback dữ liệu | Phục hồi snapshot trước migration ở đích thử nghiệm | Đạt. SQLite `quick_check` hợp lệ, có vai trò legacy, quyền dự án và bản nộp cũ. Đây là diễn tập phục hồi dữ liệu riêng, chưa chạy rollback toàn bộ dịch vụ. |

## Chạy lại trên staging cô lập

1. Build Web Fada với Node và pnpm đã ghim. Chạy `pnpm install --frozen-lockfile` rồi `pnpm run build` trong `goclaw-web/`.
2. Dùng Compose staging riêng ở cổng nội bộ 14631 và credential riêng. Giải nén `fada-app` vào thư mục mới dạng `<stage>/pr1.XXXXXXXX`, đặt nội dung Web `dist/` tại `<candidate>/ui/`. `bash tests/start_pr1_stage.sh <stage> <candidate>` xác minh image và commit, tạo SQLite legacy, chạy migration và dựng Nginx loopback ở 14632. Không dùng SQLite, volume, file khóa hoặc cấu hình production.
3. Mở SSH tunnel tới cổng staging, cấu hình `FADA_PLAYWRIGHT` và `FADA_TEST_BROWSER` nếu môi trường không dùng Playwright mặc định. Chạy `node fada-app/tests/check_access_ui.cjs` trước khi chạy ca đổi vai trò.
4. Từ candidate trên staging, đặt `FADA_ROOT=<candidate>/fixture` và `FADA_ORIGIN=http://localhost:14632`. Chạy `python3 -B tests/check_access.py --rollback`, `python3 -B tests/check_access.py`, và `python3 -B tests/check_access.py --private` theo thứ tự. Ca chính đổi vai trò và khóa tài khoản, nên dùng fixture mới khi chạy lại.

## Chuyển đổi và rollback

Việc triển khai, xoay token thật và thu hồi hàng loạt phiên production cần yêu cầu riêng. Khi được giao, chuẩn bị snapshot SQLite trước đổi vai trò và backup cấu hình, xác nhận danh sách Owner bootstrap, dừng đường vào GoClaw cũ, thay token gateway cho stack Fada và các dịch vụ nội bộ dùng cùng token. Chỉ bật cổng HTTP/WS qua Portal sau khi xác nhận token mới chạy nội bộ và token cũ không được gateway chấp nhận. Thu hồi các phiên Fada được tạo trước cửa sổ triển khai và yêu cầu đăng nhập lại. Không cần thay credential AI cá nhân trong PR 1.

Nếu rollback trước khi mở ghi, phục hồi snapshot SQLite và bản dựng từ trước migration trong khi entrypoint gateway còn đóng. Giữ token đã xoay ở máy chủ. Không nối lại cấu hình cũ có thể đưa token mới về trình duyệt. Nếu đã phát sinh giao việc hoặc bản nộp sau migration, giữ bản sao hiện trạng và đối chiếu các thay đổi trước khi phục hồi snapshot để tránh mất dữ liệu mới.

PR 2 chưa được mở. Chỉ bắt đầu sau khi PR 1 được review, merge và đưa lên staging theo yêu cầu.
