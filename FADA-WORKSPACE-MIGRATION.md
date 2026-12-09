# Chuyển Fada về một tenant công ty

## PR 1 · Phạm vi Gateway và provider

Gateway production tự báo commit `ed8578e504f5eeef098bc78423505b003d1ab634`. Đối chiếu ngày 09/12/2026 cho thấy Gateway chỉ có tenant `master`. Portal có một dự án, một task, và chưa có kết nối AI, ánh xạ tenant cá nhân hay lượt chạy cá nhân. Cần chốt lại số lượng trước cutover để phát hiện dữ liệu phát sinh sau lần kiểm kê.

- `llm_providers` đang dùng khóa duy nhất `(tenant_id, name)` cho câu lệnh upsert và registry. `display_name` là nhãn. Giữ nguyên khóa hiện có, dùng tên nội bộ cố định theo owner và dùng UUID khi thực thi. Các FK provider của heartbeat, cron, pricing và usage cap vẫn trỏ vào UUID hiện tại. Dùng `NULL` làm dấu của provider công ty.
- `gateway-overlay` áp vào ZIP xuất đúng phiên bản. Migration 101 tách provider theo owner và giữ UUID cũ của provider công ty. Khi cấu hình tenant chung, Portal dùng một đường inference cho Chat và task, với capability ngắn hạn ràng buộc owner. Gateway tra lại credential và capability trước khi gửi và sau khi nhận. Công cụ đọc task chỉ đọc task hiện tại qua kiểm tra quyền và phiên bản ở Portal. Backend PostgreSQL là đích triển khai.
- `user_agent_overrides.provider` hiện là chuỗi được lưu theo agent/user. Giữ nguyên dữ liệu cũ, thêm tham chiếu UUID khi nối đường chạy mới và xác minh tenant/owner lúc đọc. Không dùng chuỗi override cũ làm credential của Member. Cron công ty, fallback, delegate, subagent và công cụ truy cập dữ liệu cần có đường phân quyền riêng trước khi mở cho người dùng.
- Portal ghi audit thay đổi kết nối theo loại nhà cung cấp và hành động. Khi thu hồi khóa, Portal ghi hàng chờ, chặn lượt mới trong lúc chờ Gateway và kiểm tra lại quyền trước khi lưu kết quả. Kết nối OpenAI và OpenRouter mới qua kiểm tra xác thực chỉ đọc trước khi lưu. Luồng cấp tenant riêng cũ chỉ chạy nếu chưa bật tenant chung. Các bảng và dữ liệu legacy được giữ để đối chiếu và rollback.
- `company_workspace.py` xác minh UUID cấu hình phía máy chủ, slug `fada` và membership trước khi cấp capability. HTTP và WebSocket dùng định danh lấy từ phiên Portal. Quy trình phát hành sao lưu và chạy migration trên bản sao PostgreSQL. Sau khi mở ghi, không khởi động binary cũ trên database có provider cá nhân.

Nghiệm thu PR 1 trên bản sao PostgreSQL đã qua migration 101, tra cứu hai provider cùng nhãn theo đúng owner, cách ly provider khỏi registry công ty, chặn liên kết sai và chặn khóa đã thu hồi. Định danh HTTP/WebSocket và lịch sử Chat cũng đã qua kiểm tra theo Owner, Lead và Member. Phản hồi Chat được mô phỏng. Không chạy đối chiếu usage hoặc gửi yêu cầu inference ra ngoài staging.

## PR 2 · Đối chiếu nguồn dữ liệu task

Portal SQLite đang ghi trạng thái nghiệp vụ. `native_tasks.py` tạo liên kết một chiều từ task Portal sang Teams nếu có cấu hình đội. `staff_board.py` mô tả task và dự án cho Teams từ dữ liệu Portal. Bản xuất đúng Gateway kết thúc ở migration `000099`. Migration thử nghiệm `000100_fada_work_management` có trong bản cây mã cục bộ khác và tạo các bảng `fada_*` riêng.

| Dữ liệu | Nguồn Portal | Mục đích và khoảng trống trong GoClaw |
| --- | --- | --- |
| Dự án, Lead và thành viên | `projects`, `project_managers`, `people`, `locked_people` | `agent_teams` yêu cầu lead agent. Cần ánh xạ project ↔ team và ACL người dùng theo dự án. Thành viên agent của team không biểu thị quyền nhân sự. |
| ID, giao việc, hạn và ưu tiên | `jobs`, `native_task_id`, `native_task_code`, `assignment_version`, `schedule_version` | `team_tasks.assignee_user_id` nhận định danh Fada; `identifier` là mã hiển thị. Cần giữ khóa Portal cũ để link hoạt động, thêm hạn nghiệp vụ và phiên bản giao việc. `followup_at` là lịch nhắc. |
| Vòng đời nghiệp vụ | `jobs.status`, `job_history` | Trạng thái native gộp Đang làm, Cần sửa và Chờ duyệt thành `in_progress`. Đã duyệt và Hoàn thành cùng suy ra `completed`. Cần trường trạng thái nghiệp vụ và cập nhật có kiểm tra phiên bản. |
| Nháp, bản nộp, nhận xét, duyệt | `task_drafts`, `jobs.draft`, `revision`, `job_history`, `task_ai_results`, `publication_approvals` | `team_tasks.result` là một trường kết quả. Cần giữ bản nộp theo revision, người duyệt, nhận xét và nháp riêng theo người phụ trách. Nhận xét công việc có thể ánh xạ sang comment sau khi giữ nguyên actor và thời điểm. |
| Tệp và lịch sử | `attachments`, `job_history`, `job_checklist` | Cần bảo toàn dữ liệu tệp, ID tải xuống và kiểm tra quyền theo task. Đối chiếu các bản ghi `team_task_events` và `team_task_attachments` theo nội dung và quyền trước khi dùng làm đích. |
| Xuất bản và nhắc việc | `publication_approvals`, `facebook_receipts`, `personal_publication_channels`, `native_reminder_target`, `native_reminder_events` | Cần chuyển nguyên vẹn biên nhận, chống gửi lại cùng revision và phạm vi nhóm Telegram. Giữ token Facebook cá nhân trong kho mã hóa hiện tại. |

Chỉ chuyển nguồn ghi sau khi tác vụ import chạy lại an toàn, đối chiếu dữ liệu và quyền thành công, và mọi đường ghi từ Portal, UI Teams, agent tools và worker đều đi qua cùng một API nghiệp vụ. Trong giai đoạn chuyển tiếp, các trang task, Teams và link cũ vẫn mở dữ liệu Portal. Bản ghi liên kết phía GoClaw dùng để điều hướng.

Workspace dùng chung phiên Portal cho Công việc, Chat, Agent, Skill, Memory, Vault và Teams. Chat và Memory thuộc riêng tài khoản. Vault hỗ trợ tài liệu văn bản cá nhân, công ty hoặc dự án. Quyền xem dự án được suy ra từ quyền quản lý hoặc task được giao. Memory cá nhân chỉ được đính vào lượt chạy của chủ tài khoản. Công cụ đọc task kiểm tra lại quyền và phiên bản tại Portal. Các phép tìm kiếm Vault/Memory bản này dùng nội dung văn bản, lập chỉ mục embedding của GoClaw nằm ngoài luồng Fada hiện tại.

## Phát hành

Script phát hành khóa ghi Portal và dừng riêng Gateway Fada trước khi chụp PostgreSQL cuối. Sau đó dùng database bản sao, mount binary Gateway và hai file SQL migration 101, xác nhận migration sạch rồi mới chuyển vhost. Giữ database cũ, bản sao SQLite, tệp cấu hình và checksum. Nếu phải quay lại sau khi mở ghi, giữ Gateway và PostgreSQL mới để binary cũ không đọc provider cá nhân và để đối chiếu các thay đổi mới.
