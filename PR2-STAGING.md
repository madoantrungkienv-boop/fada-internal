# PR 2 · Tenant và credential AI cá nhân

## Phạm vi

Nhánh PR 2 bắt đầu từ main tại commit dc3d6e77928de504aaf9066601dc6cb8d9e2c24e. Staging dùng GoClaw ed8578e504f5eeef098bc78423505b003d1ab634 và image sha256:a28e154ed78ace6f14a028b48be91233eea2c44df4b60fadddda7d72049030e5. Không thay đổi gateway Go, dữ liệu task, lịch Telegram hay cách xuất bản Facebook.

## Tenant, lượt chạy và vòng đời credential

- Portal xác minh tài khoản hoạt động rồi cấp hoặc nối lại một tenant GoClaw riêng theo định danh tài khoản cố định. Chạy dở có thể phục hồi bằng slug nhất quán. Mapping sai hoặc membership đã bị thu hồi khiến lượt chạy dừng. Lead và Owner chạy AI cá nhân bằng tenant và credential của chính họ.
- Provider, agent, skill grant và inference được gọi bằng các API key nội bộ ngắn hạn, giới hạn tenant và người dùng. Khóa chạy model chỉ có quyền operator.write. Khóa quản lý tài nguyên chỉ được giữ phía máy chủ và được thu hồi sau khi dùng. Hạn sống là 120 giây, kể cả khi không thể thu hồi ngay.
- Portal đối chiếu tenant, provider, model và chủ sở hữu agent trước khi chạy. Agent cho task không bật memory hay model fallback. Phiên chạy của gateway thuộc tenant đã cấp. Lead xem đầu ra do thành viên nộp theo quyền dự án. Bản nháp, hướng dẫn riêng và nội dung agent ngoài task giữ phạm vi tài khoản.
- Đổi credential, ngắt kết nối hoặc khóa tài khoản làm mất hiệu lực cho lượt mới, đồng thời ghi trạng thái dọn provider cũ vào SQLite. Tài nguyên đã vô hiệu hóa được giữ làm dấu chặn tái sử dụng. Worker thử lại nếu gateway tạm lỗi. Lượt đang chạy được kiểm tra lại theo phiên, quyền dự án, tài nguyên được chia sẻ, phiên bản giao việc và credential trước khi ghi đầu ra. Callback OpenRouter đến sau khi người dùng thay đổi kết nối không ghi đè cấu hình mới.
- SQLite giữ run ID của GoClaw, tenant, model, thời điểm bắt đầu/kết thúc và token gateway ghi nhận. ID này dùng đối chiếu, không thay cho báo cáo usage bên cung cấp.

## Kiểm thử

| Ca nghiệm thu | Kết quả |
| --- | --- |
| Gọi cấp tenant cùng lúc, tiếp tục sau gián đoạn, mapping sai | Đạt trên gateway staging thật. Mỗi Member nhận một tenant. Mapping sai và thu hồi membership dừng trước inference. |
| Cách ly A/B và agent/skill | Đạt với API quản trị GoClaw thật. Luồng inference thành công dùng mô phỏng trong ca chức năng. |
| Upstream từ chối credential, rồi chạy lại | Đạt qua Portal HTTP với 401 mô phỏng. Không ghi lượt bị từ chối. |
| Đổi, ngắt hoặc khóa tài khoản đang chạy | Đạt với upstream mô phỏng. Kết quả cũ không được lưu, B tiếp tục chạy. Ca dọn dẹp bị lỗi rồi chạy lại đã vô hiệu hóa provider ở gateway staging thật. |
| Giao, nhận, chạy, nộp, duyệt | Đạt qua HTTP với inference mô phỏng. Lead không có lượt inference trong ledger của ca này. |
| Hồi quy PR 1 trên bản PR 2 | Đạt trên Edge với cả năm nhóm truy cập. HTTP, WebSocket, audit, migration và rollback SQLite vẫn qua các ca hồi quy. |
| Usage thực tế của Member A, Member B và Lead | Chờ hai kết nối được nhập trên staging và báo cáo từ nhà cung cấp. |

Chạy tests/check_personal_tenants.py và tests/check_ai_lifecycle.py với đối số là thư mục stack staging độc lập. Script tests/start_pr2_usage_stage.sh dựng môi trường browser riêng qua cổng 14635. Sau khi hai Member tự kết nối, chạy tests/run_live_usage.py --run trên fixture này. Script ghi một dấu đánh dấu trước mỗi lượt thật để tránh tự động gửi lại nếu kết quả chưa rõ.

OpenRouter có thể cung cấp tổng usage theo key qua API key metadata. Với nguồn không truy cập được số liệu theo key, đối chiếu run ID, thời gian UTC, model và usage ở dashboard nhà cung cấp. Cần đủ ba nguồn A, B và Lead trong cùng cửa sổ đo trước khi mở PR.

## Migration và rollback

Migration SQLite chỉ bổ sung bảng và cấp tenant khi tài khoản lần đầu dùng phần runtime mới. Trước cutover riêng, chạy deployment/retire_legacy_ai.py ở chế độ chỉ đọc để kiểm kê provider Fada từ luồng cũ còn hoạt động ở master. Chỉ dùng --apply trong cửa sổ được cấp phép. Provider có chủ sở hữu không xác minh được phải kiểm tra thủ công. Ghi lại danh sách disable trong nhật ký vận hành qua công cụ gateway. Chưa triển khai production.

Nếu rollback, dừng Portal và giữ snapshot SQLite cùng dữ liệu gateway trong cửa sổ bảo trì. Không bật lại đường chạy shared/master hoặc provider đã vô hiệu hóa. Giữ lại ledger, mapping và các bản nộp mới khi phục hồi.
