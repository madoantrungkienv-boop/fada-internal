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

### Diễn tập nhập dữ liệu vào `team_tasks`

`fada-app/tests/rehearse_team_tasks.sh` tạo hai database cô lập từ bản sao Gateway. Script chỉ đọc SQLite và PostgreSQL production để tạo bản sao. Database diễn tập phải có tên `fada_task_trial_*` và không được cấu hình cho Gateway đang phục vụ người dùng.

- Tạo team theo dự án và task theo ID Portal trong tenant `fada`. UUID được sinh ổn định từ tenant và ID gốc. Trạng thái GoClaw phục vụ hiển thị cùng với trạng thái nghiệp vụ Fada, phiên bản bản nộp, phiên bản giao việc và hạn gốc. Giữ URL `/job/<id>` và lưu nguyên liên kết GoClaw cũ. Chưa gộp task thử với bản ghi GoClaw đã có liên kết.
- Lưu từng hàng nguồn để đối chiếu và khôi phục, gồm nội dung bản nộp trong lịch sử, phản hồi và tác giả, nháp, phê duyệt, biên nhận, thứ tự tài liệu và toàn bộ byte của tệp. Đối chiếu sau khi đọc lại PostgreSQL. Bản ghi lịch sử cũ thiếu nội dung hoặc thiếu phiên bản được giữ theo đúng dữ liệu có sẵn. Credential và phiên người dùng nằm ngoài tập nhập task.
- Nhập lại cùng snapshot phải cho kết quả giống nhau. Snapshot khác bị từ chối để tránh ghi đè. Bộ thử khôi phục dữ liệu công việc từ PostgreSQL về một bản SQLite riêng, giữ bảng tài khoản từ bộ dữ liệu mô phỏng, rồi kiểm tra các URL cũ và luồng Lead/Member trên bản khôi phục. Không gửi Telegram, đăng Facebook hoặc gọi model trong diễn tập.

### Nguồn ghi PostgreSQL

Khi cài `FADA_WORK_DATABASE_FILE`, Portal dùng PostgreSQL cho toàn bộ giao dịch nghiệp vụ, gồm cả kiểm tra phiên, quyền dự án và quyền người phụ trách. Các đường ghi từ bảng Công việc và chi tiết Teams dùng cùng API của Portal. Công cụ `read_current_task` đọc theo quyền hiện tại. Kết quả AI được lưu sau khi kiểm tra lại phiên, phiên bản và người phụ trách. Worker dùng cùng kết nối để đọc task và ghi biên nhận. Cấu hình DSN lỗi phải được sửa trước khi mở dịch vụ. Portal chỉ dùng SQLite khi bỏ cấu hình PostgreSQL trong quy trình rollback.

`fada_work.jobs` là view tương thích với ID và đường dẫn cũ. Một trigger của view ghi trạng thái, người phụ trách đã ánh xạ và thông tin task vào `team_tasks`, trong cùng giao dịch với bản nộp và lịch sử. Brief, bản nộp hiện tại, địa chỉ người phụ trách, tệp và lịch sử đầy đủ nằm ở schema riêng. Trigger bảo vệ task khỏi đường ghi native của GoClaw. Bản Gateway của Fada loại task do Portal quản lý khỏi đọc task native, tự khôi phục trạng thái và hàng đợi embedding. Quyền Portal được giữ trong mỗi thao tác.

Trên staging, script `fada-app/tests/rehearse_work_writer.sh` nhập bản sao production và dữ liệu mẫu, chạy giao → nhận → nộp → yêu cầu sửa → nộp lại → duyệt → hoàn thành, đổi hạn và giao lại. Luồng chạy trên PostgreSQL trước khi xuất ngược về SQLite. Bài thử dùng mock cho model và Telegram. `fada-app/tests/check_work_gateway.sh` xác nhận Gateway độc lập khởi động mà không sửa task do Portal quản lý.

`deploy_work_database.sh` mở maintenance riêng cho Fada, sao lưu SQLite và database Gateway, tạo DB mới rồi đối chiếu từng bảng khi nhập và khi diễn tập xuất ngược. Sau kiểm tra, chỉ Portal và worker Fada được bật DSN nghiệp vụ. `rollback_work_database.sh <đường dẫn rollback-work>` dừng ghi, xuất dữ liệu PostgreSQL hiện tại và xác minh trước khi đưa SQLite trở lại. Giữ DB PostgreSQL và Gateway hiện tại để bảo toàn cấu hình phát sinh. Giao diện đã phát hành và các stack khác không cần cập nhật cho lần chuyển dữ liệu này.

Workspace dùng chung phiên Portal cho Công việc, Chat, Agent, Skill, Memory, Vault và Teams. Chat và Memory thuộc riêng tài khoản. Vault hỗ trợ tài liệu văn bản cá nhân, công ty hoặc dự án. Quyền xem dự án được suy ra từ quyền quản lý hoặc task được giao. Memory cá nhân chỉ được đính vào lượt chạy của chủ tài khoản. Công cụ đọc task kiểm tra lại quyền và phiên bản tại Portal. Các phép tìm kiếm Vault/Memory bản này dùng nội dung văn bản, lập chỉ mục embedding của GoClaw nằm ngoài luồng Fada hiện tại.

## Phát hành

### Agent và Skill GoClaw trong công việc

`FADA_NATIVE_WORK=1` bật danh mục tài nguyên GoClaw và đường chạy từ chi tiết task. GoClaw lưu agent, tệp hướng dẫn và phiên bản skill trong kho native. Lead có thể chia sẻ tài nguyên mình sở hữu cho dự án. Portal kiểm tra quyền trên task, phạm vi dự án, phiên bản và người phụ trách. Gateway kiểm tra lại quyền tài nguyên, capability và credential cá nhân. Kết quả vào bản nháp nếu ô nháp đang trống. Khi Member nộp, Lead thấy bản nộp trong Báo cáo và có thể chạy rà soát trên cùng task.

Lượt chạy trong task nạp chỉ dẫn từ Agent và nội dung `SKILL.md` có quyền sử dụng. Lượt này có workspace tạm và bộ công cụ rỗng, phù hợp với công việc dùng chỉ dẫn văn bản. Các skill cần chạy lệnh, đọc thêm tệp trong gói hoặc gọi dịch vụ ngoài cần luồng thực thi có sandbox. Việc nộp, duyệt và xuất bản tiếp tục dựa vào quyết định của người dùng.

`deploy_native_work.sh` giữ nguồn ghi PostgreSQL, sao lưu dữ liệu và chỉ thay thành phần Fada. Script dừng nếu phát hiện Agent hoặc Skill riêng trong bảng Portal liên quan cần chuyển tiếp. Bản staging dùng PostgreSQL và Gateway GoClaw thật, mô phỏng phản hồi model để kiểm tra prompt và đầu ra. Không gọi API model trả phí trong các ca nghiệm thu tự động.

Script phát hành khóa ghi Portal và dừng riêng Gateway Fada trước khi chụp PostgreSQL cuối. Sau đó dùng database bản sao, mount binary Gateway và hai file SQL migration 101, xác nhận migration sạch rồi mới chuyển vhost. Giữ database cũ, bản sao SQLite, tệp cấu hình và checksum. Nếu phải quay lại sau khi mở ghi, giữ Gateway và PostgreSQL mới để binary cũ không đọc provider cá nhân và để đối chiếu các thay đổi mới.
