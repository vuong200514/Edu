# 08 · Chạy demo và deploy

Bản demo gồm trang chat, widget, ClickHouse và dữ liệu mẫu, chạy bằng một lệnh. Cần Docker Desktop.

## Chạy demo

1. Tạo tệp `.env` ở thư mục gốc, điền khóa AI. Bỏ trống thì demo chỉ trả lời được vài câu đơn giản như “Có bao nhiêu học sinh?”.

   ```
   LLM_PROVIDER=anthropic
   LLM_MODEL=claude-haiku-5-5
   WIDGET_API_KEY=
   ```

   `LLM_PROVIDER` nhận `anthropic`, `openai`, `gemini` hoặc `kingofapi`.

   Riêng Gemini có thể xoay tua nhiều model. Khi model chính hết lượt hoặc quá tải, hệ thống chuyển sang model kế tiếp rồi tự quay lại sau. Model im quá 4 giây thì hệ thống hỏi thêm model kế tiếp và lấy câu trả lời đến trước:

   ```
   LLM_PROVIDER=gemini
   LLM_MODEL=gemini-3.1-flash-lite
   LLM_FALLBACK_MODELS=gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.5-flash
   ```

2. Chạy lệnh sau. Lần đầu mất vài phút để tải và build.

   ```powershell
   docker compose -f compose.demo.yaml up --build -d --wait
   ```

3. Mở `http://127.0.0.1:8010/` để chat nguyên trang với giao diện LMS (thanh bên, lịch sử, 4 giao diện), hoặc `http://127.0.0.1:8010/nhung-thu` để xem nút nổi trên một trang mẫu.

Người hỏi mặc định là lãnh đạo `gd_minhtri`. Đặt `WIDGET_PERSONA=gv_thilan` trong `.env` rồi chạy lại lệnh trên để xem dưới quyền một giáo viên.

Mỗi tài khoản được 100 câu trả lời một ngày, vòng tròn cạnh tên cho biết còn bao nhiêu. Đổi bằng `WIDGET_DAILY_QUESTIONS`, `0` là không giới hạn.

Đặt `WIDGET_SWITCH_ACCOUNTS=1` để đổi tài khoản ngay trên trang (với widget thì thêm `accounts: true` khi mount). Mỗi lần đổi, server ký JWT, đọc bảng `permission` và mở RLS cho đúng người đó. Lựa chọn nằm trong cookie có chữ ký. **Không cần mật khẩu, nên chỉ dùng để demo**: ai mở được trang cũng chọn được mọi tài khoản.

```powershell
docker compose -f compose.demo.yaml stop
```

Lệnh trên dừng demo và giữ dữ liệu. Thay `stop` bằng `down -v` để xóa hết và làm lại từ đầu.

## Trong đó có gì

| Dịch vụ | Việc | Khi giao cho công ty |
|---|---|---|
| `chat` | Xử lý chat, gọi AI, phục vụ widget | **Giao image này** |
| `clickhouse` | Dữ liệu cho AI đọc | Dùng ClickHouse có sẵn của họ |
| `setup` | Nạp dữ liệu mẫu, tạo view và tài khoản, chạy xong thì thoát | Không dùng |
| `sample-postgres` | Giữ dữ liệu gốc mẫu lúc nạp | Không dùng |

AI chỉ đọc ClickHouse. `chat` không có địa chỉ PostgreSQL. Nó giữ mật khẩu quản trị ClickHouse, vì phần kiểm tra quyền và tạo tài khoản theo từng người cần mật khẩu này. **Không chạy `setup` với cơ sở dữ liệu thật**, vì nó xóa rồi tạo lại các bảng trong PostgreSQL. Với nguồn thật dùng `backend.load_school`, lệnh này chỉ đọc PostgreSQL.

## Deploy lên máy chủ

1. **Dựng máy chủ** theo [deploy/README.md](../deploy/README.md). Thư mục đó có sẵn `compose.yaml` và lệnh tạo mật khẩu.
2. **Mở cổng** cho reverse proxy, không mở thẳng ra internet.
3. **Chạy một bản duy nhất** của `chat` và giữ volume của nó, vì lịch sử chat nằm ở đó.
4. **Nối vào LMS.** Reverse proxy của LMS chuyển `/widget/v1/` và `/api/assistant/chat` tới container, có HTTPS, giữ nguyên `Host`, gửi `X-Forwarded-Proto` và tắt buffering.
5. **Gắn widget** vào layout của LMS bằng hai thẻ script.

   ```html
   <script src="/widget/v1/assistant.js"></script>
   <script>Assistant.mount({ title: 'LMS AI', theme: 'bold' })</script>
   ```

6. **Kiểm tra** `GET /healthz` trong container, rồi hỏi một câu đã biết đáp án.

## Còn thiếu để dùng thật

- **Đăng nhập.** Ai mở trang cũng hỏi với `WIDGET_PERSONA` và dùng chung khóa AI. Backend của LMS cần gửi danh tính đã xác thực, và hàm `current_user` trong [widget_app.py](../backend/widget_app.py) kiểm tra nó.
- **Dữ liệu của công ty.** View, mô tả cột, công thức và quyền hiện viết cho dữ liệu mẫu, phải làm lại theo bảng của họ.
