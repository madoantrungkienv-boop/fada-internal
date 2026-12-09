# Chuyển Fada về một tenant công ty

## PR 1 · Phạm vi Gateway và provider

Gateway production tự báo commit `ed8578e504f5eeef098bc78423505b003d1ab634`. Đối chiếu ngày 09/12/2026 cho thấy Gateway chỉ có tenant `master`. Portal có một dự án, một task, và chưa có kết nối AI, ánh xạ tenant cá nhân hay lượt chạy cá nhân. Cần chốt lại số lượng trước cutover để phát hiện dữ liệu phát sinh sau lần kiểm kê.

- `llm_providers` đang dùng khóa duy nhất `(tenant_id, name)` cho câu lệnh upsert và registry. `display_name` là nhãn. Giữ nguyên khóa hiện có, dùng tên nội bộ cố định theo owner và dùng UUID khi thực thi. Các FK provider của heartbeat, cron, pricing và usage cap vẫn trỏ vào UUID hiện tại. Dùng `NULL` làm dấu của provider công ty.
- `gateway-overlay` áp vào ZIP xuất đúng phiên bản và bổ sung lớp PostgreSQL cho owner, thế hệ credential, mã hóa, revoke và tra cứu theo tài khoản đã được xác thực. Query store cũ loại provider có owner, kể cả đường nạp registry lúc khởi động. Đường chạy cá nhân mới tra lại credential trước từng request/retry và sau khi model trả về. Nó chưa được nối vào HTTP, WebSocket, Chat hoặc task. Backend SQLite của Gateway không được bật cho chế độ này.
- `user_agent_overrides.provider` hiện là chuỗi được lưu theo agent/user. Giữ nguyên dữ liệu cũ, thêm tham chiếu UUID khi nối đường chạy mới và xác minh tenant/owner lúc đọc. Không dùng chuỗi override cũ làm credential của Member. Cron công ty, fallback, delegate, subagent và công cụ truy cập dữ liệu cần có đường phân quyền riêng trước khi mở cho người dùng.
- Portal bổ sung audit cho lưu, thay, cập nhật và ngắt kết nối. Audit chỉ ghi loại nhà cung cấp, định danh và hành động. Đường đang chạy vẫn dùng `personal_tenants.py`, `scoped_gateway.py`, `goclaw_bridge.py` và `ai_lifecycle.py`. Chỉ đánh dấu luồng provisioning tenant cá nhân là đã thay thế sau khi endpoint tenant chung, chuyển đổi credential, quyền tài nguyên và thu hồi đã được nối và xác minh.
- Chuyển đổi phải xác minh tenant `fada` bằng UUID lưu phía máy chủ và ánh xạ người dùng từ cookie Fada. Kiểm kê từng tenant cá nhân hiện có. Giữ dữ liệu nguồn, ghi ánh xạ ID cũ/mới và đối chiếu lịch sử/agent/memory với quyền mới trước khi đổi đường chạy. Không nạp bản ghi lịch sử vào registry công ty. Khi đã tạo provider cá nhân ở Gateway, chỉ phục hồi binary cũ cùng snapshot tương ứng hoặc giữ ingress Gateway đóng trong lúc phục hồi.

## PR 2 · Đối chiếu nguồn dữ liệu task

Portal SQLite đang ghi trạng thái nghiệp vụ. `native_tasks.py` tạo liên kết một chiều từ task Portal sang Teams nếu có cấu hình đội. `staff_board.py` mô tả task và dự án cho Teams từ dữ liệu Portal. Migration GoClaw `000100_fada_work_management` tạo các bảng `fada_*` riêng, không đổi `team_tasks` thành nguồn ghi.

| Dữ liệu | Nguồn Portal | Mục đích và khoảng trống trong GoClaw |
| --- | --- | --- |
| Dự án, Lead và thành viên | `projects`, `project_managers`, `people`, `locked_people` | `agent_teams` yêu cầu lead agent. Cần ánh xạ project ↔ team và ACL người dùng theo dự án. Thành viên agent của team không biểu thị quyền nhân sự. |
| ID, giao việc, hạn và ưu tiên | `jobs`, `native_task_id`, `native_task_code`, `assignment_version`, `schedule_version` | `team_tasks.assignee_user_id` nhận định danh Fada; `identifier` là mã hiển thị. Cần giữ khóa Portal cũ để link hoạt động, thêm hạn nghiệp vụ và phiên bản giao việc. `followup_at` là lịch nhắc. |
| Vòng đời nghiệp vụ | `jobs.status`, `job_history` | Trạng thái native gộp Đang làm, Cần sửa và Chờ duyệt thành `in_progress`. Đã duyệt và Hoàn thành cùng suy ra `completed`. Cần trường trạng thái nghiệp vụ và cập nhật có kiểm tra phiên bản. |
| Nháp, bản nộp, nhận xét, duyệt | `task_drafts`, `jobs.draft`, `revision`, `job_history`, `task_ai_results`, `publication_approvals` | `team_tasks.result` là một trường kết quả. Cần giữ bản nộp theo revision, người duyệt, nhận xét và nháp riêng theo người phụ trách. Nhận xét công việc có thể ánh xạ sang comment sau khi giữ nguyên actor và thời điểm. |
| Tệp và lịch sử | `attachments`, `job_history`, `job_checklist` | Cần bảo toàn dữ liệu tệp, ID tải xuống và kiểm tra quyền theo task. Đối chiếu các bản ghi `team_task_events` và `team_task_attachments` theo nội dung và quyền trước khi dùng làm đích. |
| Xuất bản và nhắc việc | `publication_approvals`, `facebook_receipts`, `personal_publication_channels`, `native_reminder_target`, `native_reminder_events` | Cần chuyển nguyên vẹn biên nhận, chống gửi lại cùng revision và phạm vi nhóm Telegram. Giữ token Facebook cá nhân trong kho mã hóa hiện tại. |

Chỉ chuyển nguồn ghi sau khi tác vụ import chạy lại an toàn, đối chiếu dữ liệu và quyền thành công, và mọi đường ghi từ Portal, UI Teams, agent tools và worker đều đi qua cùng một API nghiệp vụ. Trong giai đoạn chuyển tiếp, các trang task và link cũ vẫn mở dữ liệu Portal. Bản ghi liên kết phía GoClaw dùng để điều hướng.

Chat, Memory và Vault cần kiểm tra ACL theo đối tượng trước khi hiển thị cho Member. Không mở proxy native tenant-wide chỉ vì người dùng đã qua đăng nhập Fada. Phạm vi cá nhân và phạm vi dự án phải được suy ra từ người dùng và ACL ở máy chủ, kể cả khi truy cập qua công cụ agent.
