# Luồng công việc Fada trong GoClaw

Bản này dùng GoClaw Gateway ed8578e và cùng phiên giao diện cho Chat, Agent, Skill, Teams và Công việc Fada. Màn đăng nhập và trình chọn provider GoClaw vẫn dùng mã gốc. Khi Gateway xác nhận phiên đã gắn với tenant Fada, giao diện dùng tenant đó ngay.

Công việc Fada dùng hai bảng nghiệp vụ PostgreSQL dành cho giao việc theo người và lịch sử các lần nộp/duyệt. Bảng Teams gốc tiếp tục quản lý nhiệm vụ của agent. Phiên bản này lưu trạng thái mỗi việc Fada ở một nguồn ghi duy nhất.

## Dựng

Dùng Python 3.11 trở lên, bản xuất `GoClaw-Gateway-ed8578e.zip`, và một thư mục đích chưa tồn tại.

```sh
python upstream-fada/prepare.py /path/to/GoClaw-Gateway-ed8578e.zip /path/to/fada-clean
cd /path/to/fada-clean/GoClaw-Gateway
go build -o goclaw .
cd ui/web
pnpm install --frozen-lockfile
pnpm build
```

Dùng PostgreSQL riêng cho Fada, chạy migration với binary mới và đặt `GOCLAW_FADA_PERSONAL_ENABLED=1`. Tạo tenant `fada` qua quản trị GoClaw. Trong Fada, tenant `admin` giao và duyệt việc, còn `operator` và `member` nhận và nộp bài. ID nhân sự có dạng `fada-` theo sau bởi 24 ký tự hex.

Thành viên nhập ID trong tab Pairing của GoClaw và trình mã hiển thị cho quản trị viên qua kênh xác thực nội bộ. Quản trị viên duyệt hoặc thu hồi thiết bị trong phạm vi tenant Fada bằng phiên Owner GoClaw. Khóa quản trị chỉ lưu ở máy chủ. Các yêu cầu HTTP và WebSocket lấy danh tính từ phiên đã duyệt.

Trong trang Agent, Member dùng form tạo agent gốc với lựa chọn model cá nhân cho Công việc. Trong tab skill tùy chỉnh, Member tải ZIP qua nút Upload gốc. Skill lưu riêng theo người tạo. Kết nối OpenAI hoặc OpenRouter cá nhân được cấu hình khi chạy công việc, và bài vẫn có thể nộp thủ công.

## Kiểm thử staging

Chạy `node upstream-fada/staging-workflow.cjs` với Node.js 22 qua tunnel `127.0.0.1:14701` của stack thử nghiệm. Cấp token staging qua biến môi trường `FADA_CLEAN_TOKEN`. Có thể cung cấp Playwright qua `FADA_PLAYWRIGHT` và đường dẫn trình duyệt qua `FADA_TEST_BROWSER` để chạy thêm luồng trình duyệt. Script tạo người dùng và task tạm, mô phỏng vòng giao, nhận, nộp, sửa và duyệt, kiểm tra cách ly người được giao và từ chối duyệt bản cũ. Script thu hồi khóa thử, xóa thành viên thử và để lại lịch sử task thử cho đối soát. Dùng cơ sở dữ liệu mới hoàn toàn cho production.

Đặt `FADA_TEST_PAIRING=1` và `FADA_TEST_SKILL_ZIP` trỏ đến một ZIP thử có `SKILL.md` ở thư mục gốc. Bài kiểm thử xác nhận Pairing, thu hồi phiên trên HTTP và WebSocket, và Member tạo Agent/Skill trong GoClaw. Credential giả chỉ dùng để xác nhận lưu, đọc trạng thái cá nhân và thu hồi. Bài chạy Agent/Skill đầu cuối qua bộ mô phỏng kiểm tra credential đến transport, nội dung brief, hướng dẫn Agent/Skill và nộp bản nháp. Bộ mô phỏng chỉ được nạp vào binary thử riêng.
