# Deploy lên Ubuntu

Chạy hai container: `chat` (web và AI) và `clickhouse` (nơi AI đọc). `sync` đọc PostgreSQL ở chế độ chỉ đọc, chép dữ liệu và quyền sang ClickHouse rồi thoát. `chat` không có link PostgreSQL, nhưng giữ mật khẩu quản trị ClickHouse vì phần kiểm tra quyền cần nó.

**Không chạy `db.seed_postgres` hay `backend.demo_setup` với link PostgreSQL thật.** Hai lệnh đó xóa rồi tạo lại toàn bộ bảng.

## 1. Trên máy Windows: xuất image và chép sang

```powershell
docker build -t lms-chat:1.0 -f docker/Chat.Dockerfile .
docker save -o lms-chat.tar lms-chat:1.0
ssh USER@IP "mkdir -p ~/lms"
scp lms-chat.tar deploy/compose.yaml deploy/make-env.sh USER@IP:~/lms/
```

Image này build cho `amd64`. Máy chủ ARM phải build lại.

## 2. Trên Ubuntu: cài Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER   # đăng xuất rồi SSH lại
```

## 3. Cấu hình

```bash
cd ~/lms
docker load -i lms-chat.tar
sh make-env.sh
nano .env
```

Điền `POSTGRES_OLTP_URL` (link Aiven, giữ `?sslmode=require`) và `WIDGET_API_KEY` (khóa AI, đúng với `LLM_PROVIDER`). Các mật khẩu ClickHouse đã được sinh sẵn. Giữ nguyên chúng sau lần chạy đầu.

## 4. Chạy

```bash
docker compose up -d --wait
docker compose logs sync                # phải có “Đã nạp dữ liệu và quyền”
curl http://127.0.0.1:8010/healthz      # phải ra {"ready":true}
```

## 5. Mở từ máy mình

Trang chat chưa có đăng nhập: ai mở được cũng hỏi bằng quyền `WIDGET_PERSONA` và tiêu khóa AI. Vì vậy cổng chỉ mở trong máy chủ, xem qua SSH:

```powershell
ssh -N -L 8010:127.0.0.1:8010 USER@IP
```

Rồi mở http://127.0.0.1:8010.

## Dữ liệu mới, xem lỗi, dừng

Lấy lại dữ liệu và quyền mới từ PostgreSQL. Phải dừng chat trước, vì chat đang chạy sẽ từ chối trả lời khi bảng quyền đổi:

```bash
docker compose stop chat
docker compose run --rm sync
docker compose start chat
```

```bash
docker compose logs -f chat
docker compose stop              # dừng, giữ dữ liệu. `down -v` xóa cả ClickHouse và lịch sử chat
```
