# Nghiệm thu và bàn giao Fada

Cập nhật ngày 09/12/2026 theo giờ Việt Nam. [PR #1](https://github.com/madoantrungkienv-boop/fada-internal/pull/1) đã merge vào `main` tại `dc3d6e77928de504aaf9066601dc6cb8d9e2c24e` và đã chạy trên staging.

| Hạng mục | Kết quả staging | Bằng chứng còn thiếu |
| --- | --- | --- |
| PR #2 · Cách ly tenant và credential | API tài nguyên GoClaw staging thật đã qua kiểm thử cấp tenant, tách tài nguyên, đổi khóa, ngắt kết nối, khóa người dùng và dọn provider. Inference của bộ hồi quy được mô phỏng. | Staging usage chưa ghi nhận kết nối của A hoặc B và chưa có lượt gọi thật. Cần hai tài khoản thanh toán độc lập, usage phía nhà cung cấp khớp lượt chạy của từng Member và bằng chứng Lead không bị tính phí trong cùng cửa sổ đo. |
| Portal · Giao việc đến hoàn thành | Giao, nhận, chạy agent, đưa đầu ra vào bản nháp, nộp, yêu cầu sửa, nộp lại, duyệt và hoàn thành đã qua HTTP. Đổi hạn giữ trạng thái đang làm. Giao lại đưa task về Đã giao và chặn người cũ nộp. Duyệt bản cũ trả 409. Sau khi phục hồi SQLite, chạy lại toàn bộ vòng này thành công. | Bổ sung kết quả chạy model thật ở bước nghiệm thu usage. |
| Telegram · Mẫu cố định | Kiểm thử mẫu, topic, đổi hạn và giao lại, timeout không rõ kết quả, restart, chống worker gửi trùng, xác nhận thủ công và audit đã qua với transport mô phỏng. Edge xác nhận Owner có thể đối soát, Lead và Member nhận 403 khi gọi API đối soát. Gateway staging đã xác nhận RPC `send` tồn tại qua yêu cầu thiếu tham số, không gửi tin. | Cần bot và nhóm Telegram staging riêng để xác nhận tin thực nhận, topic hiển thị và đối soát bằng ID thật. |
| Phân quyền | Đạt trên Edge với Owner, Lead, Member A, Member B và khách. Qua HTTP và WebSocket, các hành động trái quyền bị chặn và socket cũ đóng sau khoảng một giây khi thu hồi phiên. | — |
| Sao lưu và phục hồi | SQLite đã kiểm tra integrity, chạy nghiệp vụ trên bản sao và quay lại dữ liệu gốc. Nginx staging đã chuyển sang Portal chạy bản khôi phục rồi quay lại upstream cũ. Xác minh đăng nhập và dữ liệu qua cả ba bước. PostgreSQL khôi phục được vào database riêng với 99 bảng. Gateway GoClaw mới đã chạy với database và 314 tệp volume phục hồi. Bộ kiểm thử tenant và luồng công việc đã qua trên gateway này. | — |
| Production | Fada `/health`, Fada `/join` và GoClaw hiện tại `/overview` đều trả HTTP 200 ở lần kiểm tra chỉ đọc. | Chờ staging đạt, PR được duyệt và merge, và quyền triển khai production được xác nhận. Cần kiểm tra lại sau cutover. |

## Truy cập staging qua SSH tunnel

- **14632** chạy bản PR #1 đã merge.
- **14635** dành riêng cho đối chiếu usage của hai Member. Vào [Kết nối AI cá nhân](http://localhost:14635/work/ai) bằng đúng tài khoản fixture. Với OpenRouter, hoàn tất cả bước xác nhận callback. Với OpenAI, lưu kết nối và chuẩn bị bảng usage theo project hoặc key đủ để đối chiếu. Chỉ chạy nghiệm thu sau khi có phạm vi đo Lead tương ứng.
- **14642** chạy bản workflow và Telegram. Mục [Nhắc việc và tích hợp](http://localhost:14642/channels?view=company) dành cho Owner. Dùng tài khoản staging riêng để cấu hình bot cho nhóm thử nghiệm.

## Vận hành

- Quản lý và nhân viên thao tác trực tiếp trong Portal. Dùng dữ liệu Portal để xác định người phụ trách, hạn, phiên bản nộp, trạng thái duyệt và báo cáo. Agent Team liên kết mở được công việc qua liên kết Portal.
- Worker Telegram lấy hạn, người phụ trách và topic từ Portal rồi gửi mẫu cố định qua channel GoClaw đã gắn với `fada-manager`. Việc dựng mẫu không gọi model. Mỗi tin có mã đối soát. Khi GoClaw nhận lệnh gửi, Fada giữ lượt đó ở trạng thái chưa xác nhận. Owner tìm mã trong nhóm, nhập ID tin đã thấy và lưu xác nhận. Khi không thấy tin, xem log của channel và kiểm tra đích nhận trước khi gửi tay. Worker không tự gửi lại lượt có kết quả chưa rõ. Dữ liệu từ worker cron cũ giữ nguyên khóa chống gửi trùng. Các cron cũ còn chờ cần được kiểm kê ở cửa sổ chuyển đổi.
- Chạy `fada-app/tests/check_native_reminders.py`, `check_ai_lifecycle.py`, `check_access_ui.cjs` và `check_access.py` trên fixture dành riêng. Các script `check_staging_restore.sh`, `check_restored_gateway.sh` và `check_staging_cutover.sh` kiểm tra phục hồi PostgreSQL/volume, chạy lại gateway và đổi upstream Portal. Bản chụp chứa khóa và dữ liệu nội bộ cần giữ quyền đọc hạn chế.
- Trước production, chốt commit và quyền triển khai, lưu bundle tĩnh cùng cấu hình Nginx, chụp nhất quán Portal SQLite và khóa mã hóa, sao lưu cơ sở dữ liệu và volume GoClaw Fada. Kiểm tra kế hoạch thu hồi phiên và provider legacy trong tài liệu PR #1 và PR #2. Dùng cửa sổ bảo trì riêng cho Fada và ghi nhận trạng thái các tác vụ nhắc trước/sau cutover. Khi rollback sau khi đã mở ghi, giữ bản sao hiện trạng và đối chiếu các bản nộp mới trước khi phục hồi dữ liệu.
- Sau triển khai, kiểm tra Fada đăng nhập, giao và hoàn thành task thử nghiệm, phân quyền, WebSocket và worker. Đối chiếu song song [GoClaw hiện tại](https://app.mkstudio.io.vn/overview) qua HTTP và phiên thử có quyền.
