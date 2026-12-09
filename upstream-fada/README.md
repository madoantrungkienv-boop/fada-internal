# Fada trên GoClaw Gateway ed8578e

Phần này bổ sung mục **Công việc Fada** vào một bản GoClaw Gateway trống. Mục này dùng phiên, bố cục, API Teams và bảng công việc gốc. Các trang đăng nhập, thiết lập model, Chat, Agent và Skill vẫn dùng mã upstream.

## Dựng từ bản xuất

Dùng Python 3.11 trở lên và bản xuất nguồn `GoClaw-Gateway-ed8578e.zip`. Chọn một thư mục đích chưa tồn tại.

```sh
python upstream-fada/prepare.py /path/to/GoClaw-Gateway-ed8578e.zip /path/to/fada-clean
cd /path/to/fada-clean/GoClaw-Gateway/ui/web
pnpm install --frozen-lockfile
pnpm build
```

Script kiểm tra SHA-256 của ZIP trước khi giải nén. Diff giao diện gồm route, một mục ở sidebar và thành phần chọn đội dùng lại bảng Teams gốc. Backend và schema sử dụng bản GoClaw gốc. Cài Gateway theo hướng dẫn trong bản xuất, dùng cơ sở dữ liệu mới cho stack Fada.

## Nghiệm thu trước khi chuyển tên miền

- Xác thực qua GoClaw, mở trình thiết lập provider/model và xác nhận Agent, Skill, Chat mở trong cùng phiên.
- Dùng GoClaw Teams làm bảng công việc. Bổ sung quyền Lead/Member, giao việc theo người, nhận và nộp bài, duyệt và báo cáo vào quy trình native.
- Kiểm tra Member chạy agent và skill trong task bằng model cá nhân và vẫn có thể nộp bài thủ công.
- Hoàn thành kiểm tra Lead/Member trên staging trước khi chuyển tên miền sang stack sạch. Chuẩn bị cách đưa tên miền trở lại stack đang phục vụ.

Chạy `node upstream-fada/staging-smoke.cjs` bằng Node.js 22 và Playwright khi có stack thử nghiệm trống qua tunnel `127.0.0.1:14701`. Cấp token staging qua biến môi trường `FADA_CLEAN_TOKEN`. Script xác minh đăng nhập, mở trình chọn provider, tạo hai agent và một task tạm qua API GoClaw, mở task trên bảng rồi xóa dữ liệu thử. Script không gọi model.
