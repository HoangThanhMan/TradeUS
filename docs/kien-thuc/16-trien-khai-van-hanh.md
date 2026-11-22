# 16 — Triển khai và vận hành

File này giải thích **cách hệ thống được đóng gói và chạy**, và lý do đằng sau từng quyết định. Hướng dẫn thao tác từng bước (lệnh cụ thể, chọn server, DNS, firewall) nằm ở `docs/deployment.md`.

---

## 1. Container hoá

### 1.1. Mỗi service một image
Mỗi service có Dockerfile riêng. Hai nhóm:

**Service Python** dùng **build nhiều giai đoạn (multi-stage)**:
1. Giai đoạn build: cài công cụ biên dịch, tạo virtualenv, cài thư viện.
2. Giai đoạn chạy: chỉ copy virtualenv và mã nguồn sang một image Python gọn, chạy bằng **người dùng không phải root**.

Lý do: image chạy không chứa trình biên dịch và cache cài đặt → nhỏ hơn, ít bề mặt tấn công hơn. Chạy không-root giảm thiệt hại nếu service bị khai thác.

prediction-service cài **PyTorch bản CPU** thay vì bản mặc định (kèm CUDA, vài GB) — bản mặc định làm build quá thời gian trên máy chủ không có GPU.

**Service TypeScript** (api-gateway, ws-gateway, user-service, collector) được build với **ngữ cảnh là thư mục gốc monorepo**, vì chúng cần các package dùng chung trong `packages/`.

Một bài học khi đóng gói: package dùng chung `auth-shared` khai báo NestJS là dependency thường (đúng ra nên là peer dependency), nên trong image có **hai bản NestJS** — một của ứng dụng, một lồng trong package. Guard trong package nhận lớp `Reflector` từ bản lồng, còn ứng dụng cung cấp `Reflector` từ bản kia → dependency injection không khớp, api-gateway khởi động lại liên tục. Cách sửa trong Dockerfile là xoá bản NestJS lồng để Node tìm lên bản của ứng dụng. Cách sửa gốc là chuyển sang peer dependency.

### 1.2. `.dockerignore`
Loại `node_modules`, cache, file môi trường khỏi ngữ cảnh build: build nhanh hơn và không vô tình đưa bí mật vào image.

---

## 2. Docker Compose: hai file xếp lớp

### 2.1. `docker-compose.dev.yml` — môi trường phát triển
- Khai báo 16 service: hạ tầng (RabbitMQ, MongoDB, Redis, Qdrant), thu thập (collector), AI (sentiment, prediction, chat-agent), cảnh báo (email, alert, subscription), backend (api-gateway, user-service), WebSocket (2 gateway), Nginx.
- **Không có service `web`**: frontend chạy trên máy bằng `npm run dev` để có hot reload.
- Mọi service mở cổng ra máy host (để debug bằng Compass, giao diện RabbitMQ, gọi thẳng API).
- Mật khẩu mặc định đơn giản (admin/password, guest/guest), Redis không mật khẩu.
- Dùng **YAML anchor** cho biến môi trường chung (URL RabbitMQ, Redis, MongoDB, JWT…) để không lặp lại ở từng service.
- Một mạng bridge chung `tradex-network`; các service gọi nhau bằng **tên service** (ví dụ `http://user-service:3010`).
- Volume bền cho dữ liệu RabbitMQ, MongoDB, Redis, Qdrant.

### 2.2. `docker-compose.prod.yml` — lớp phủ production
Không phải một file độc lập mà là **lớp phủ** chạy chồng lên file dev (dùng cờ `-f` hai lần). Nó thay đổi:

| Thay đổi | Lý do |
|---|---|
| **Gỡ mọi cổng công khai** của hạ tầng và service nội bộ (dùng thẻ `!override` để xoá danh sách cổng của file dev) | MongoDB/Redis không mật khẩu mở ra internet thường bị quét và xoá sạch trong vài giờ |
| Chỉ Nginx (cổng 80) và web mở ra; cổng web bind vào `127.0.0.1` | Mọi truy cập từ ngoài đi qua Caddy → Nginx |
| Mọi thông tin đăng nhập lấy từ `.env` | Không có bí mật trong file Compose |
| Redis có mật khẩu | Phòng thủ thêm một lớp |
| `restart: always` | Tự chạy lại khi lỗi hoặc khi máy khởi động lại |
| Xoay vòng log (10 MB × 3 file mỗi container) | Máy chạy lâu không bị đầy đĩa vì log |
| Thêm service `web` với các biến `NEXT_PUBLIC_*` truyền qua **build args** | Các biến này phải có lúc build |
| `CORS_ORIGINS` cho các gateway | Chỉ tên miền thật được gọi API |

Yêu cầu Docker Compose từ 2.24 (để có `!override`). Trước khi chạy nên kiểm tra kết quả hợp nhất hai file.

**Cảnh báo quan trọng**: không bao giờ chạy riêng file dev trên máy chủ công khai.

### 2.3. Thứ tự khởi động và healthcheck
- Hạ tầng có healthcheck riêng: RabbitMQ (`rabbitmq-diagnostics ping`), MongoDB (lệnh ping), Redis (`redis-cli ping`), Qdrant (thử mở cổng TCP — image Qdrant không có curl/wget).
- Service phụ thuộc dùng `depends_on` với điều kiện **đã khoẻ** (`service_healthy`): ví dụ collector chỉ chạy khi RabbitMQ khoẻ; prediction-service chờ sentiment-service khoẻ; chat-agent chờ Qdrant, MongoDB, sentiment, prediction; Nginx chờ hai ws-gateway khoẻ.
- Service Python có ba endpoint: `/health` (cơ bản), `/ready` (kiểm tra phụ thuộc: DB, RabbitMQ, mô hình đã nạp…), `/live` (tiến trình còn sống). Container healthcheck dùng `/health` hoặc `/live`.

**Vì sao phân biệt ready và live?** "Live" trả lời "có nên khởi động lại tiến trình không"; "ready" trả lời "có nên gửi request vào không". Một service còn sống nhưng chưa kết nối xong RabbitMQ thì không nên bị khởi động lại, chỉ nên chưa nhận việc.

**Hai bài học về healthcheck**:
- Healthcheck của Nginx từng dùng `localhost`: công cụ wget trong image Alpine thử IPv6 `[::1]` trước, mà Nginx chỉ nghe IPv4 → container bị đánh dấu "không khoẻ" mãi dù vẫn phục vụ bình thường. Sửa bằng `127.0.0.1`.
- Healthcheck của collector chỉ in "healthy" — không đo được việc collector **ngừng publish** (file 08). Healthcheck tốt phải đo tiến triển.

---

## 3. Mô hình mạng khi triển khai

Internet → **Caddy** (cổng 443, HTTPS) → **Nginx** (cổng 80, trên máy chủ) → các service trong mạng Docker.

- **Caddy** tự xin và gia hạn chứng chỉ Let's Encrypt; cấu hình chỉ cần tên miền và một dòng proxy về Nginx.
- **Nginx** làm mọi việc định tuyến (file 08).

**Vì sao không để Caddy định tuyến luôn?** Có thể, nhưng Caddy và Nginx xử lý thứ tự route khác nhau: Nginx chọn **tiền tố dài nhất**, còn Caddy không sắp xếp các chỉ thị proxy cùng loại theo độ cụ thể — một dòng proxy "bắt tất cả" dễ nuốt mất `/api`. Giữ định tuyến ở một nơi (Nginx, đã chạy được ở dev) và để Caddy chỉ lo TLS là cách ít rủi ro nhất.

---

## 4. Biến môi trường

### 4.1. Nhóm biến chính
| Nhóm | Biến |
|---|---|
| Hạ tầng | Tài khoản MongoDB, RabbitMQ; mật khẩu Redis |
| Bảo mật | `JWT_SECRET`, `JWT_ACCESS_EXPIRY`, `JWT_REFRESH_EXPIRY` |
| AI | `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_EMBEDDING_MODEL` |
| Chọn backend | `SENTIMENT_BACKEND` (gemini/local), `LOCAL_MODEL_VARIANT` (base/student), `AGENT_BACKEND` (gemini/rules), `EMBEDDING_BACKEND` (gemini/local) |
| Frontend | `NEXT_PUBLIC_API_URL`, `NEXT_PUBLIC_PRICE_WS_URL`, `NEXT_PUBLIC_ALERT_WS_URL`, `NEXT_PUBLIC_SENTIMENT_WS_URL` |
| CORS | `CORS_ORIGINS` |
| Dữ liệu | `BINANCE_SYMBOLS`, thông tin Reddit (tuỳ chọn) |
| Email | `EMAIL_STRATEGY` (console/smtp), thông tin SMTP |

### 4.2. Nguyên tắc
- **`.env` không bao giờ được commit** (đã có trong `.gitignore`). `.env.example` chỉ chứa tên biến và hướng dẫn.
- Bí mật sinh ngẫu nhiên đủ dài.
- Đổi `JWT_SECRET` làm mọi người bị đăng xuất.
- **Không có khoá Gemini thì hệ thống vẫn chạy**: sentiment rơi về bộ chấm từ khoá, chat rơi về planner theo luật; cả hai đều báo trạng thái suy giảm trong `/health` và trong dữ liệu lưu.
- Tên model Gemini để trong biến môi trường vì Google gỡ model khá thường xuyên; khi API bắt đầu trả 404 chỉ cần đổi biến và khởi động lại, không build lại.
- Đổi mô hình embedding phải nạp lại Qdrant từ đầu (khác số chiều).

### 4.3. Bài học về bí mật bị lộ
Khoá Gemini từng nằm làm giá trị mặc định trong code sentiment-service, bị commit lên repo công khai và **bị Google khoá**. Gmail App Password cũng từng bị ghi cứng. Hệ quả kéo dài: khoá bị khoá đã chặn việc đánh giá Gemini, chặn tạo nhãn thật cho distillation và chặn chạy thật vòng gọi Gemini của chat agent. Xoá khỏi code không xoá khỏi lịch sử Git — bí mật đã lộ phải được **thu hồi**.

---

## 5. Tài nguyên cần thiết
Đo bằng `docker stats` khi toàn bộ 17 container đang chạy ở trạng thái rảnh: **tổng khoảng 1,56 GB RAM** (lớn nhất: Qdrant ~257 MB, prediction-service ~217 MB, MongoDB ~192 MB). Image chiếm khoảng 8–10 GB đĩa.

Chạy thì 2 GB RAM là đủ, nhưng **build** (đặc biệt build Next.js) cần từ 4 GB trở lên. Bật chế độ backend cục bộ (sentiment, embedding) cần thêm khoảng 500 MB mỗi mô hình transformer.

---

## 6. Sau khi triển khai
- **Tạo tài khoản admin** (script seed) và đổi mật khẩu mặc định.
- **Thu thập tin** (kích hoạt thủ công lần đầu hoặc chờ lịch 5 phút).
- **Nạp Qdrant** bằng script ingest để chat agent tìm được tin.
- Kiểm tra bộ đệm của prediction-service đã sẵn sàng.
- Sao lưu MongoDB định kỳ.

## 7. Vận hành: những gì còn thiếu
- **Không có metrics, tracing, alerting**: chỉ có log. Không có dashboard thời gian phản hồi hay cảnh báo khi một service chết.
- **Health check đo trạng thái, chưa đo tiến triển** (collector).
- Chưa có chiến lược cập nhật không gián đoạn (khởi động lại container là mất kết nối WebSocket).
- Một máy chủ duy nhất: máy chết là toàn bộ hệ thống chết.

Chi tiết và hướng khắc phục ở file 19.
