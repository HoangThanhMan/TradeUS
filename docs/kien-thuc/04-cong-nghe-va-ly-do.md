# 04 — Công nghệ và lý do lựa chọn

Mỗi mục trả lời ba câu: **dùng để làm gì**, **thay vì lựa chọn nào khác**, **vì sao chọn**. Một số lựa chọn có cái giá phải trả — được ghi ở cột "Đánh đổi".

---

## 1. Bảng tổng hợp

| Tầng | Công nghệ | Dùng cho |
|---|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 | Giao diện web |
| Biểu đồ | KLineCharts 9 | Vẽ nến, chỉ báo kỹ thuật |
| Realtime phía client | socket.io-client | Nhận giá, sentiment, cảnh báo |
| Backend TypeScript | NestJS, Passport, JWT, Mongoose | API Gateway, User Service, WebSocket Gateway |
| Collector | Node.js + thư viện `ws`, `amqplib`, `pino` | Kết nối Binance, publish RabbitMQ |
| Backend Python | FastAPI, Pydantic, aio-pika, Motor, httpx | Các service AI, cảnh báo, email, subscription |
| ML | PyTorch (LSTM), Transformers + PEFT (LoRA) | Dự đoán giá, sentiment cục bộ |
| LLM | Google Gemini | Sentiment, chat agent, embedding |
| Message broker | RabbitMQ 3.12 (topic exchange) | Truyền sự kiện |
| Cơ sở dữ liệu | MongoDB 7 | Dữ liệu chính |
| Key–value | Redis 7 | Cooldown cảnh báo |
| Vector DB | Qdrant 1.12 | Tìm tin tức theo nghĩa |
| Proxy / LB | Nginx | Cửa vào, cân bằng tải WebSocket, rate limit |
| HTTPS (prod) | Caddy | Tự xin và gia hạn chứng chỉ TLS |
| Đóng gói | Docker, Docker Compose | Chạy toàn bộ stack |
| Monorepo | npm workspaces + Turborepo | Quản lý nhiều package TypeScript |
| CI | GitHub Actions, Ruff, pytest, ESLint, Jest | Kiểm tra tự động |
| Nguồn dữ liệu | Binance WebSocket & REST; Yahoo Finance; Reddit | Giá và tin tức |
| Thanh toán | VietQR | Mã QR chuyển khoản |

---

## 2. Frontend

### Next.js (thay vì React thuần với Vite / Create React App)
- **Định tuyến theo thư mục** (App Router): mỗi thư mục trong `app/` là một trang, không cần tự cấu hình router.
- **Có thể viết route server-side** ngay trong frontend. Dự án tận dụng điều này cho `/api/chatbot`: một proxy mỏng chạy phía server, giữ nguyên định dạng SSE, và che địa chỉ thật của chat-agent-service khỏi trình duyệt.
- Hệ sinh thái lớn, tài liệu nhiều.

**Đánh đổi**: các biến `NEXT_PUBLIC_*` được "đóng băng" vào bundle lúc build; đổi URL backend phải build lại frontend (file 16).

### KLineCharts (thay vì TradingView Lightweight Charts, Chart.js, Recharts)
- Được thiết kế riêng cho **biểu đồ tài chính**: nến, khối lượng, hàng chục chỉ báo kỹ thuật có sẵn, công cụ vẽ.
- Hiệu năng tốt với dữ liệu cập nhật liên tục.
- Chart.js/Recharts là thư viện biểu đồ chung, phải tự viết chỉ báo và tương tác vẽ.

### Tailwind CSS
- Viết style trực tiếp bằng class tiện ích, nhanh và đồng nhất, không phải đặt tên class CSS.

---

## 3. Backend TypeScript: NestJS

### NestJS (thay vì Express thuần)
- **Cấu trúc rõ ràng**: module – controller – service, phù hợp cho nhóm nhiều người.
- **Dependency Injection có sẵn**: service nhận phụ thuộc qua constructor, dễ thay thế và dễ test.
- **Guard, decorator, pipe** sẵn có: viết `@Roles(ADMIN)` hay `@Public()` lên route là đủ; `ValidationPipe` tự kiểm tra dữ liệu đầu vào theo DTO.
- **Hỗ trợ WebSocket/Socket.IO** tích hợp, nên WebSocket gateway cũng viết bằng NestJS, dùng chung kiểu cấu hình với API Gateway.
- Tích hợp tốt với Passport (xác thực) và Mongoose (MongoDB).

**Đánh đổi**: nặng hơn Express, nhiều khái niệm phải học (decorator, module, provider).

### Collector viết bằng Node.js thuần (không dùng NestJS)
Collector không có API, không có route — nó chỉ là một vòng lặp "nghe Binance → publish RabbitMQ". Dùng NestJS ở đây là thừa. Một chương trình Node nhỏ với thư viện `ws` và client AMQP dùng chung là đủ, khởi động nhanh, dễ hiểu.

---

## 4. Backend Python: FastAPI

### Vì sao các service AI viết bằng Python
Toàn bộ hệ sinh thái ML (PyTorch, Transformers, PEFT, scikit-learn, thư viện Gemini) mạnh nhất ở Python. Viết phần AI bằng TypeScript sẽ thiếu thư viện hoặc phải gọi chéo ngôn ngữ.

### FastAPI (thay vì Flask, Django)
- **Bất đồng bộ (async) gốc**: một service có thể đồng thời giữ kết nối RabbitMQ, gọi HTTP sang service khác và phục vụ request, không bị chặn.
- **Pydantic**: kiểm tra và chuyển đổi dữ liệu tự động; cấu hình đọc từ biến môi trường bằng `pydantic-settings`.
- **Tự sinh tài liệu API** tại `/docs`.
- Flask đồng bộ theo mặc định; Django quá nặng cho các service nhỏ chỉ có vài endpoint.

### Vì sao các service cảnh báo/email/subscription cũng dùng Python
Chúng nhỏ và giống nhau về cấu trúc (một consumer RabbitMQ + vài endpoint). Viết chung một kiểu (FastAPI + aio-pika) giúp nhóm tái sử dụng khuôn mẫu: cấu hình, kết nối RabbitMQ, bộ endpoint `/health`, `/ready`, `/live`.

### Thư viện Python đáng chú ý
- **aio-pika**: client RabbitMQ bất đồng bộ.
- **Motor**: driver MongoDB bất đồng bộ.
- **httpx**: client HTTP bất đồng bộ để gọi service khác.
- **aiosmtplib**: gửi email bất đồng bộ.

---

## 5. Messaging: RabbitMQ

### RabbitMQ (thay vì Kafka, Redis Pub/Sub, gọi HTTP trực tiếp)

| Lựa chọn | Ưu | Nhược với dự án này |
|---|---|---|
| HTTP trực tiếp | Đơn giản | Nguồn phát phải biết mọi nơi nhận; lỗi lan truyền |
| Redis Pub/Sub | Rất nhẹ, đã có Redis | Không có hàng đợi bền vững, không ack; consumer offline là mất tin; không có định tuyến theo mẫu |
| Kafka | Thông lượng cực lớn, lưu log lâu dài, phát lại được | Vận hành nặng (cluster, partition); quá mức cần thiết cho vài trăm thông điệp/giây |
| **RabbitMQ** | Định tuyến linh hoạt bằng topic exchange, có ack, có queue bền vững khi cần, giao diện quản lý web | Phải vận hành thêm một broker |

Lý do quyết định:
- **Topic exchange với ký tự đại diện** (`price.#`, `sentiment.alert.#`) cho phép mỗi consumer chọn đúng loại sự kiện mình quan tâm.
- **Có thể chọn bền vững hay không theo từng queue**: queue email cần bền vững (không được mất yêu cầu gửi mail), queue giá realtime thì không cần (giá cũ không còn giá trị). RabbitMQ cho phép cả hai.
- Lưu lượng của dự án (vài trăm thông điệp/giây) nằm thoải mái trong khả năng của RabbitMQ.
- Có giao diện quản lý ở cổng 15672 để quan sát exchange, queue, tốc độ.

---

## 6. Lưu trữ dữ liệu

### MongoDB (thay vì PostgreSQL/MySQL)
- Dữ liệu có **cấu trúc lồng nhau và thay đổi thường xuyên**: một bài tin có metadata tuỳ nguồn (Yahoo khác Reddit), một bản ghi sentiment có thể thêm trường mới (ví dụ trường `backend` được thêm sau).
- Document JSON khớp tự nhiên với dữ liệu trao đổi giữa các service.
- Driver tốt cho cả TypeScript (Mongoose) và Python (Motor).
- Các quan hệ giữa dữ liệu đơn giản (user – yêu cầu VIP), không cần JOIN phức tạp.

**Đánh đổi**: không có ràng buộc khoá ngoại và transaction đa bảng đơn giản như SQL; ví dụ khi duyệt VIP, việc cập nhật user và cập nhật yêu cầu VIP là hai thao tác riêng.

### Redis (thay vì lưu cooldown trong MongoDB hoặc trong RAM service)
- Cooldown là dữ liệu **ngắn hạn, tự hết hạn**. Redis có TTL gốc: tạo khoá với thời hạn N giây, hết hạn tự xoá. Không cần job dọn dẹp.
- Nếu lưu trong RAM của service: khởi động lại là mất, và nếu chạy nhiều bản sao thì mỗi bản có cooldown riêng.
- Nếu lưu trong MongoDB: phải tự viết logic hết hạn; chậm hơn.

Lưu ý: README cũ mô tả Redis như "cache cho user-service", nhưng trong mã nguồn hiện tại user-service **không** dùng Redis. Package dùng chung có sẵn lớp tiện ích Redis (cache, rate limit, pub/sub) nhưng nơi thực sự dùng Redis là symbol-alert-service.

### Qdrant (thay vì tìm kiếm từ khoá trong MongoDB, hay pgvector, Pinecone)
- Cần **tìm tin theo nghĩa**: câu hỏi "vì sao ETH giảm?" phải khớp bài viết về "Ethereum slides on regulatory fears" dù không trùng từ.
- Qdrant mã nguồn mở, chạy được bằng một container, có **lọc theo payload** (chỉ tìm tin của `ETHUSDT`) kết hợp với tìm vector.
- Có **chế độ nhúng (embedded)** chạy trong tiến trình Python mà không cần container — nhờ đó test trên CI chạy được mà không cần dựng Qdrant thật.
- Pinecone là dịch vụ trả phí bên ngoài; pgvector cần PostgreSQL mà dự án không dùng.

---

## 7. AI/ML

### PyTorch cho LSTM
Chuẩn phổ biến trong nghiên cứu, huấn luyện được trên Google Colab với GPU, lưu checkpoint gồm trọng số + tham số scaler + cấu hình để service nạp lại đúng kiến trúc.

### Gemini (thay vì OpenAI GPT, Claude, mô hình tự host)
- Có gói miễn phí phù hợp cho đồ án sinh viên.
- Hỗ trợ **function calling** cho chat agent và **API embedding** cho Qdrant trong cùng một nhà cung cấp, một khoá API.

**Đánh đổi đã thực sự xảy ra**: phụ thuộc một nhà cung cấp bên ngoài. Trong quá trình làm, khoá Gemini bị Google khoá (vì từng bị commit lên repo public), và một số tên model từng dùng bị Google gỡ. Hệ quả này là lý do dự án thiết kế **đường dự phòng** cho mọi chỗ dùng Gemini: sentiment có mô hình cục bộ và bộ chấm theo từ khoá; chat agent có planner theo luật; embedding có mô hình cục bộ. Tên model được đọc từ biến môi trường để đổi không cần build lại.

### RoBERTa cục bộ + LoRA
- Một mô hình nhỏ (~82 triệu tham số) chạy được trên CPU, không tốn phí, nhanh hơn gọi API khoảng 5 lần.
- LoRA chỉ huấn luyện ~0,36% tham số — làm được trên máy cá nhân.

### Không dùng framework agent (LangChain, LlamaIndex)
Vòng lặp agent chỉ vài chục dòng: gửi tin nhắn, nếu model yêu cầu công cụ thì chạy, gửi kết quả lại, lặp tối đa 3 lần. Viết tay giúp **toàn bộ luồng điều khiển nhìn thấy được**, dễ log, dễ test; tránh phụ thuộc một framework lớn thay đổi API thường xuyên.

---

## 8. Hạ tầng

### Nginx (thay vì để client gọi thẳng từng service)
- Một cổng 80 duy nhất cho mọi thứ: frontend, REST, WebSocket, chat.
- Cân bằng tải hai WebSocket gateway với `ip_hash` (sticky theo IP).
- Rate limit, timeout, header chuẩn cho WebSocket.
- Nhẹ, ổn định, cấu hình bằng một file.

### Caddy cho HTTPS ở production
Caddy tự xin và tự gia hạn chứng chỉ Let's Encrypt chỉ với một dòng cấu hình. Đặt Caddy phía trước Nginx giúp tách hai việc: Caddy lo TLS, Nginx lo định tuyến nội bộ.

### Docker Compose (thay vì Kubernetes)
- Một file khai báo toàn bộ 16–17 container, chạy bằng một lệnh.
- Đủ cho một máy chủ đơn; Kubernetes quá phức tạp cho phạm vi đồ án.
- Có `depends_on` với điều kiện `service_healthy` để sắp xếp thứ tự khởi động.

### npm workspaces + Turborepo (thay vì nhiều repo riêng)
Xem file 05.

---

## 9. Nguồn dữ liệu

### Binance
- API công khai, miễn phí, không cần khoá để đọc dữ liệu thị trường.
- Có cả WebSocket (realtime) và REST (lịch sử).
- Thanh khoản lớn nhất thị trường nên dữ liệu đại diện tốt.

### Yahoo Finance và Reddit
- Yahoo: tin tài chính theo từng mã (BTC-USD, ETH-USD…), không cần khoá.
- Reddit: thảo luận cộng đồng trong các subreddit crypto; cần client id/secret, nên là **tuỳ chọn** — để trống thì chỉ thu Yahoo.

### VietQR
Chuẩn QR chuyển khoản liên ngân hàng tại Việt Nam (dựa trên chuẩn EMV). Mọi ứng dụng ngân hàng Việt Nam quét được, tự điền sẵn số tài khoản, số tiền và nội dung. Không cần tích hợp cổng thanh toán (cần đăng ký doanh nghiệp, phí giao dịch). Đổi lại, việc xác nhận đã nhận tiền là thủ công (admin duyệt).
