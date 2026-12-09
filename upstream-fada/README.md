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

Dùng PostgreSQL riêng cho Fada, chạy migration với binary mới và đặt `GOCLAW_FADA_PERSONAL_ENABLED=1`. Tạo tenant `fada` qua quản trị GoClaw. Trong Fada, tenant `admin` giao và duyệt việc, còn `operator` và `member` nhận và nộp bài. Dùng khóa đăng nhập GoClaw có scope ghi, ràng buộc với tenant và ID người dùng. Mỗi ID cho kết nối model cá nhân có dạng `fada-` theo sau bởi 24 ký tự hex. Khóa quản trị chỉ dành cho người vận hành. Phần Công việc hiện xác thực phiên token, còn đăng nhập Pairing cần cách xác minh danh tính tài khoản riêng trước khi dùng với luồng này.

## Kiểm thử staging

Chạy `node upstream-fada/staging-workflow.cjs` với Node.js 22 qua tunnel `127.0.0.1:14701` của stack thử nghiệm. Cấp token staging qua biến môi trường `FADA_CLEAN_TOKEN`. Có thể cung cấp Playwright qua `FADA_PLAYWRIGHT` và đường dẫn trình duyệt qua `FADA_TEST_BROWSER` để chạy thêm luồng trình duyệt. Script tạo người dùng và task tạm, mô phỏng vòng giao, nhận, nộp, sửa và duyệt, kiểm tra cách ly người được giao và từ chối duyệt bản cũ. Script thu hồi khóa thử, xóa thành viên thử và để lại lịch sử task thử cho đối soát. Dùng cơ sở dữ liệu mới hoàn toàn cho production.

Lần kiểm thử HTTP dùng credential giả để xác nhận lưu, đọc trạng thái cá nhân và thu hồi. Cần kiểm tra thêm lượt chạy Agent/Skill có phản hồi trước khi phát hành.
