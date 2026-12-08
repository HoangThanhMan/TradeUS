# TradeUS — Tổng hợp project

> Nền tảng phân tích giao dịch crypto theo thời gian thực: giá Binance stream lên
> giao diện chart, kèm phân tích sentiment tin tức, dự đoán giá bằng LSTM,
> backtest chiến lược và chatbot trả lời dựa trên dữ liệu thật của hệ thống.

- **Loại project:** đồ án (capstone) nhóm 3 người, Khoa CNTT — ĐH Khoa học Tự nhiên, ĐHQG-HCM.
- **Thời gian:** 11/2025 – 09/2026.
- **Trạng thái:** hệ thống portfolio/học thuật — **chưa từng phục vụ người dùng thật, không đặt lệnh, không xử lý tiền thật.**
- **Demo:** <https://www.youtube.com/watch?v=X3NT7YbfFSU>
- **Tên gọi khác trong repo:** `USTrading` (README), `tradex` (tên monorepo/package).

| MSSV | Thành viên |
|---|---|
| 22120192 | Nguyễn Đăng Long |
| 22120200 | Hoàng Thanh Mẫn — backend, hạ tầng, đánh giá mô hình ML |
| 22120212 | Trần Đức Minh |

---

## 1. Tính năng chính

| Nhóm | Nội dung |
|---|---|
| **Chart** | Single chart cập nhật mỗi giây; multi-chart 2–4 cặp (1x1, 1x2, 2x1, 2x2); multi-timeframe (1s, 1m, 1h, 1d); ~10 indicator (MA, EMA, BOLL, SAR, RSI, MACD, VOL…); công cụ vẽ (trendline, Fibonacci). Dùng KLineCharts. |
| **AI** | Dự đoán giá LSTM → tín hiệu BUY/SELL/HOLD; sentiment tin tức (6 cảm xúc + điểm `[-1, +1]`); chatbot tool-calling + truy xuất tin tức từ Qdrant. |
| **Backtest** | Template chiến lược (MA Crossover, Bollinger Bounce, RSI, MACD Cross, Volume Breakout) + strategy builder nhiều điều kiện. **Chạy hoàn toàn trên trình duyệt** (`apps/web/app/backtest`), không có backend. |
| **User & VIP** | JWT (access + refresh); 3 role `user` / `vip` / `admin`; đăng ký VIP tháng/năm thanh toán qua VietQR; admin duyệt yêu cầu VIP và cấu hình QR. |
| **Alert** | Cảnh báo theo symbol, cooldown bằng Redis TTL, đẩy qua WebSocket và email. |

---

## 2. Kiến trúc

![Architecture](assets/images/architecture.png)

Hệ thống đi qua 3 phiên bản: **monolith → microservices → event-driven (hiện tại)**
với message broker, load balancer và container hoá toàn bộ.

### 11 service

| Service | Runtime | Port | Vai trò |
|---|---|---|---|
| `nginx` | Nginx | 80 | Điểm vào duy nhất, load balance tầng WebSocket |
| `api-gateway` | NestJS | 3001 | Định tuyến, xác thực JWT, proxy tới backend |
| `user-service` | NestJS | 3010 | User, role, yêu cầu VIP, cấu hình QR |
| `ws-gateway-1/2` | NestJS | 3002/3003 | Đẩy dữ liệu tới browser qua Socket.IO |
| `collector-price` | Node/TS | — | Client WebSocket Binance, publish lên RabbitMQ |
| `sentiment-service` | FastAPI | 8001 | Thu thập tin tức + chấm sentiment |
| `prediction-service` | FastAPI | 8002 | Suy luận LSTM trên buffer giá cuộn |
| `email-service` | FastAPI | 8003 | Consume event, gửi mail |
| `symbol-alert-service` | FastAPI | 8004 | Cảnh báo ngưỡng, cooldown Redis |
| `symbol-subscription-service` | FastAPI | 8005 | User theo dõi symbol nào |
| `chat-agent-service` | FastAPI | 8006 | Agent tool-calling + truy xuất tin tức |

Hạ tầng đi kèm: **Next.js** (frontend, port 3000), **MongoDB**, **Redis**, **RabbitMQ**, **Qdrant**.

### Ba đường đi dữ liệu

1. **Stream (giá realtime):** Binance futures WS → `collector-price` → RabbitMQ → `ws-gateway-N` → browser (Socket.IO).
2. **Request/response:** Browser → Nginx → `api-gateway` (validate JWT một lần) → backend tương ứng.
3. **Chat (SSE):** Browser → Next.js route `/api/chatbot` → `chat-agent-service` → prediction/sentiment/Qdrant → stream câu trả lời về qua SSE.

### Vì sao event-driven (RabbitMQ thay vì HTTP giữa các service)

Giá có **một producer, nhiều consumer không liên quan nhau**. Với topic exchange,
collector publish một lần và không cần biết ai nghe; thêm consumer chỉ là thêm
queue binding. Hệ quả:

- **Cô lập lỗi** — gateway chết không làm dừng ingest; queue giữ message chờ.
- **Scale độc lập** — gateway scale theo số user, collector scale theo số symbol.
- **Backpressure** — consumer chậm thì queue của nó dài ra, không chặn producer.

### Exchange (tất cả loại `topic`)

| Exchange | Publisher | Consumer | Binding |
|---|---|---|---|
| `tradex.prices` | `collector-price` | cả 2 ws-gateway | `price.#` |
| `sentiment.exchange` | `sentiment-service` | ws-gateway, alert service | `sentiment.result.#`, `sentiment.batch.#`, `sentiment.alert.#` |
| `alert.exchange` | `symbol-alert-service` | ws-gateway, email service | `alert.notification.#`, `alert.email.#` |
| `email.exchange` | `email-service` | status consumers | — |
| `news.exchange` | thu thập tin | pipeline sentiment | — |
| `prediction.exchange` | `prediction-service` | cập nhật sentiment | — |

> **Chi tiết quan trọng:** mỗi gateway bind **queue riêng** nên cả hai nhận **mọi**
> message (fan-out). Nếu dùng chung queue, RabbitMQ sẽ round-robin và mỗi update
> chỉ tới được một nửa số user. Chia tải nằm ở tầng **connection** (Nginx), không
> phải tầng **message**.

---

## 3. Tầng realtime

- `collector-price` subscribe 5 symbol (BTC, ETH, BNB, SOL, XRP; `BINANCE_SYMBOLS` trong compose) trên Binance **spot** `wss://stream.binance.com:9443`: kline 9 interval (1m → 1w) và một stream trade để dựng nến 1s. Publish với routing key `price.<symbol>`.
- Gateway gom client vào **Socket.IO room** theo `symbol:interval` (vd `BTCUSDT:1m`); khi subscribe sẽ gửi trước **500 nến lịch sử** từ Binance REST. Snapshot này dùng chung: các request đồng thời cùng `symbol:interval` chỉ gọi Binance một lần, và kết quả được cache tối đa một cây nến.
- Nginx dùng **`ip_hash`** vì state subscription nằm trong bộ nhớ gateway → client phải luôn quay về cùng gateway.
- Giới hạn per-IP: `limit_req` 10 req/s (burst 20), `limit_conn` 50 kết nối.
- Backend Nginx resolve lúc request (`resolver 127.0.0.11` + biến trong `proxy_pass`) để một service chết không làm Nginx không khởi động được.

### Số liệu đo được

Môi trường: 1 laptop (i7-11800H, 16 thread, 7 GB RAM), bộ sinh tải và service chạy chung 1 host. Script, file JSON gốc và cách chạy lại nằm trong [`scripts/loadtest/`](scripts/loadtest/README.md).

**Capacity** (`capacity.mjs`):
- Mỗi gateway giới hạn **1 vCPU**; mỗi client nhận 10 update/s.
- SLO: p99 latency publish → client ≤ 100 ms, mất ≤ 0.1%.
- Mỗi cấu hình chạy 3 lần.

| Gateway | Client tối đa đạt SLO | p99 | Lượt gửi/s | Mất message |
|---|---|---|---|---|
| 1 | **5,000** (3/3 lần; gãy ở 5,500) | 49–51 ms | 50,000 | 0 |
| 2 | **10,000** (3/3 lần; gãy ở 11,000) | 55–56 ms | 100,000 | 0 |

- **Mở rộng tuyến tính 2.0×** vì mỗi replica có queue riêng.
- **Nút cổ chai:** syscall `writev` của Socket.IO, một lần cho mỗi message tới mỗi socket.
- **Bộ sinh tải không phải nút cổ chai:** CPU ≤ 22% mỗi worker, độ trễ event loop ≤ 1.3 ms.
- **Load test gọi thẳng vào gateway, không qua Nginx:** mọi client chung một IP, nên `ip_hash` sẽ dồn hết vào một replica, và `limit_conn 50` cũng sẽ chặn.

> Bảng cũ (1,000 client, 1,154 msg/s) đã bị bỏ, vì hai lý do. Thứ nhất, nó được đo khi bug consumer trùng (bảng bug bên dưới) vẫn còn, nên chỉ đếm một nửa luồng giá. Thứ hai, lần chạy đó không lưu file kết quả gốc.

**Điểm yếu đã biết:** `ip_hash` chia theo IP chứ không theo tải (nhiều user sau
một NAT dồn vào một gateway), và gateway restart sẽ mất subscription của client.
Hướng sửa: gateway stateless — đưa subscription vào Redis + Socket.IO Redis adapter
(chưa làm).

---

## 4. Service, xác thực và dữ liệu

### Xác thực (`@tradex/auth-shared`)

- Passport strategy `local` (login) và `jwt` (các request sau).
- Guard `JwtAuthGuard`, `RolesGuard`, `LocalAuthGuard`; decorator `@Roles()`, `@CurrentUser()`, `@Public()`.
- Access + refresh token; mật khẩu được hash.
- **Trade-off:** backend tin tưởng gateway → ai gọi thẳng được backend là bỏ qua auth. Chấp nhận được trong một Docker network nội bộ; nếu public thì cần service-to-service auth hoặc network policy.

### Kho dữ liệu

| Store | Dùng cho |
|---|---|
| **MongoDB** | `users`, `vip_requests`, `qr_configs`, `collected_news`, `sentiments`, `subscriptions`. Chọn vì document lồng nhau và schema thay đổi liên tục. |
| **Redis** | Cooldown cảnh báo: `SETEX alert:cooldown:<user>:<symbol>` với TTL — hết hạn chính là hết cooldown. **Không** phải cache chung (user-service không có code Redis). |
| **Qdrant** | 227 embedding bài báo trong collection `news_chunks` (payload: symbol, title, link, published_at) — phục vụ tool `search_news`. |

### Shared packages (npm workspaces + Turborepo)

| Package | Nội dung |
|---|---|
| `@tradex/amqp-client` | Kết nối, publisher, consumer RabbitMQ |
| `@tradex/auth-shared` | Strategy, guard, decorator, password service |
| `@tradex/database` | Mongoose module + schema, Redis module |
| `@tradex/shared-types` | DTO và enum dùng chung với frontend (`UserRole`…) |

Các service Python đều có bộ endpoint `/health`, `/ready`, `/live`
(`/live` cho container healthcheck, `/ready` báo trạng thái dependency).

### Design pattern tiêu biểu

Repository (`UserRepository`), Dependency Injection (NestJS), Adapter (chuẩn hoá
kline Binance), Observer/Pub-Sub (RabbitMQ), Strategy (các guard `CanActivate`),
Template Method (Passport strategy), Facade (`AuthService`), Factory/Builder (payment).

---

## 5. Thành phần AI — và kết quả đánh giá thật

> Hai trong ba thành phần đã được đánh giá có baseline, và **cả hai đều cho kết
> quả âm tính**. Project ghi nhận trung thực điều này thay vì giấu đi.

### 5.1 Dự đoán giá (LSTM) — `prediction-service`

- Feature: `log_ret`, `volume_log`, `sentiment`, `rsi`, `macd`, `bb_width`; scale bằng `RobustScaler`.
- Cửa sổ 24 nến → dự đoán log return nến kế tiếp → BUY/SELL/HOLD.
- Train trên Colab (PyTorch, Adam, MSE), serve dạng TorchScript; cần đủ 24 nến mới trả lời (cold start trả lỗi rõ ràng "need 24, have N").

| Mô hình (4,995 nến BTCUSDT 1h, split theo thời gian) | RMSE (log-ret) | Directional accuracy |
|---|---|---|
| Naive (dự đoán 0) | 0.005874 | — |
| Majority class | — | **50.9%** |
| Persistence | 0.008396 | 48.0% |
| **LSTM** | 0.005883 | **49.1%** |

- **Mô hình không có edge về hướng giá** — thua cả baseline majority-class, RMSE còn tệ hơn dự đoán "không đổi".
- Harness tái lập đúng test RMSE gốc của notebook (367.95 USD, sai số 0.0000) trước khi so sánh → số liệu đáng tin.
- **Phát hiện bug train/serve skew:** `bb_width` lúc train là phần trăm (`4.269930`), lúc serve là tỉ lệ (`0.042699`) — lệch **100x**. Đã có unit test ghim cả hai giá trị.
- Chi tiết: [`services/prediction-service/eval/report.md`](services/prediction-service/eval/report.md)

### 5.2 Sentiment — `sentiment-service`

Hai backend hoán đổi qua `SENTIMENT_BACKEND`:

- `gemini` (mặc định): phân loại 6 cảm xúc (Optimism, Greed, Excitement, Fear, Anger, Pessimism) + điểm `[-1, +1]` + symbol bị ảnh hưởng.
- `local`: RoBERTa trên CPU; `LOCAL_MODEL_VARIANT=base` (checkpoint công khai) hoặc `student` (thêm LoRA adapter tự train).

Mỗi document lưu lại **backend nào đã chấm điểm** — vì code cũ nuốt mọi exception
và trả mock, khiến API key chết trông giống hệt pipeline khoẻ mạnh.

**Fine-tune LoRA:** rank 16, alpha 32, target `query`/`value` trên
`mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis`, 2 head (MSE cho
score + CrossEntropy cho emotion), 300,295 tham số train được (0.36% của 82M).

| Trên 50 bài gán nhãn tay | `base` (không train) | `student` (LoRA) | Gemini |
|---|---|---|---|
| Sentiment-bucket accuracy | **66.0%** | 58.0% | 56.0% |
| Emotion accuracy | n/a (3 lớp) | 28.0% | 24.0% |
| Latency / bài | ~41 ms | 41 ms | 229 ms |
| Chi phí biên | $0 | $0 | ~1350 input token/bài |

- Floor majority-class: 36.0%; 50 bài eval không trùng 140 train / 36 val.
- **Fine-tune làm mô hình tệ đi 8 điểm.** Nguyên nhân là **nguồn nhãn**: Gemini key bị khoá trước khi export dữ liệu train, nên 176 dòng mang nhãn từ keyword fallback — student học bắt chước regex.
- Không đưa biến thể local nào vào production. Phát hiện hợp lệ duy nhất: checkpoint công khai *chưa train* thắng API trả phí (66% vs 56%, nhanh 5.6x, miễn phí).
- Chi tiết: [`services/sentiment-service/training/report.md`](services/sentiment-service/training/report.md)

### 5.3 Chat agent — `chat-agent-service`

| Tool | Nguồn |
|---|---|
| `get_prediction(symbol)` | `prediction-service` |
| `get_sentiment_summary(symbol, days?)` | `sentiment-service` |
| `search_news(query, symbol?)` | Qdrant top-k trên `news_chunks` |

- Vòng Gemini function-calling, tối đa **3 vòng tool**; tool cùng vòng chạy song song (`asyncio.gather`); trả lời stream qua **SSE** (giữ nguyên wire format cũ nên frontend không phải sửa).
- **Tool không bao giờ raise** — lỗi trả về `{"error": ...}` để model báo lại, câu trả lời xuống cấp thay vì request lỗi 500.
- Kết quả được làm gọn trước khi đưa cho model (bỏ mã màu/emoji, đổi số sentiment thành chữ).
- Mỗi lượt sinh **trace** (tool nào, tham số gì, mất bao lâu).
- `AGENT_BACKEND=rules`: planner keyword tất định dùng chung đường thực thi, làm fallback khi Gemini lỗi và ghi rõ là không có model viết câu trả lời.
- **Giới hạn trung thực:** vòng gọi Gemini chưa từng chạy thật vì key bị khoá; tool, retrieval, trace và streaming thì đã chạy.

---

## 6. Chất lượng: test và các bug đáng kể

### Test

| Phần | Lệnh | Test |
|---|---|---|
| `@tradex/amqp-client` | `npm test` | 9 test: reconnect/resubscribe (mock amqplib, fake timers), chặn subscribe trùng queue |
| `ws-gateway` | `npx jest` | 10 test: cache snapshot + gộp request, wiring module (1 consumer), gộp broadcast `stats` |
| `prediction-service` | `pytest tests/test_indicators.py` | 17 test indicator |
| `chat-agent-service` | `pytest tests` | 58 test (Qdrant embedded + stub embedder) |
| `sentiment-service` | `pytest tests/test_local_backend.py` | 14 test backend (2 tự skip khi không có torch) |
| `user-service` | `npx jest` | 1 test |

- Các suite trên đều **hermetic** (không cần MongoDB/RabbitMQ/API key/tải model). Các `tests/test_main.py` cần hạ tầng thật nên phải chạy kèm Docker Compose.
- Test có broker thật (kết quả trước/sau trong `scripts/loadtest/README.md`):
  - `chaos-rabbit-outage.mjs`: tắt RabbitMQ khi đang chạy;
  - `delivery-check.mjs`: đếm message tới client;
  - `capacity.mjs`: tìm mức tải tối đa.

### Bug tiêu biểu và bài học

| # | Bug | Bài học |
|---|---|---|
| 1 | Nginx không khởi động nếu một backend `upstream` chết (resolve hostname lúc parse config) → sập cả đường WebSocket | Thành phần dùng chung không được biến lỗi một service thành lỗi toàn hệ thống. Sửa bằng `resolver` + biến. |
| 2 | `collector-price` ngừng publish ở 52,366 message nhưng health vẫn báo `klineConnected: true` | Health check phải đo **tiến triển** (thời gian từ message cuối), không chỉ trạng thái kết nối. *Chưa sửa.* |
| 3 | `search_news` embed query đồng bộ trong async handler → 25 s | Chuyển sang `asyncio.to_thread` → **52 ms**. Một lời gọi CPU đồng bộ chặn mọi request khác. |
| 4 | `/health` tạo Qdrant client thứ hai → đụng lock của client đầu → báo lỗi giả | Health check chỉ quan sát, không cấp phát tài nguyên. |
| 5 | Gmail app password và Gemini key bị commit làm default trong `config.py` | Xoá khỏi code không xoá khỏi git history — phải thu hồi credential. Key bị khoá đã chặn 4 hạng mục công việc. |
| 6 | Test `app.controller.spec.ts` vẫn assert `"Hello World!"` mặc định — chưa từng được chạy | Test không chạy không phải coverage. Chạy thật một lần là lộ ra ngay. |
| 7 | `@tradex/amqp-client` reconnect một lần rồi bỏ cuộc. Sau 33 s RabbitMQ sập, **0/100** client nhận lại giá, mà `/health` vẫn xanh. Lần resubscribe còn biến queue non-durable thành durable | Backoff mũ + jitter, resubscribe với option gốc, quá 30 lần thì thoát để container restart, `/health/ready` trả 503. Kết quả **100/100** client nhận lại giá, tất cả trong ≤ 5.6 s. |
| 8 | Module khai báo lại `PriceConsumerService` → Nest tạo 2 instance → 2 consumer trên cùng queue, RabbitMQ round-robin, bản không có handler bỏ đi **50% giá** (200/400) | Provider trùng trong DI không báo lỗi. Thêm chặn subscribe trùng queue (lỗi ngay lúc khởi động) + test wiring module → 400/400. |
| 9 | Mỗi connect/disconnect gửi `stats` tới **mọi** client → bão kết nối tốn O(N²) packet (frontend không dùng event này). Ramp 4k → 8k client mất 758 s, 891 kết nối timeout | Tìm ra nhờ profile (35% CPU). Gộp tối đa 1 lần/giây → 42.5 s, 0 lỗi. |
| 10 | Mỗi subscribe gọi Binance REST một lần cho mỗi symbol → 1,000 client ≈ 5,000 request vào rate limit theo IP | Cache + gộp request đồng thời → 10 request cho 1,000 client. |

### Chưa có

CI, integration test liên service, E2E browser test, metrics/tracing/alerting.

---

## 7. Chạy và triển khai

```bash
cp .env.example .env            # điền GEMINI_API_KEY, JWT_SECRET, ...
docker compose -f docker-compose.dev.yml up --build
# Frontend ở môi trường dev chạy trên host:
npm install && npm run dev      # Turborepo: dev / build / lint / test
```

- `docker-compose.dev.yml`: 16 service hạ tầng + backend (không có `web`).
- `docker-compose.prod.yml`: thêm service `web` → 17 container; hướng dẫn deploy ra domain HTTPS (Caddy) ở [`docs/deployment.md`](docs/deployment.md).
- Biến môi trường quan trọng: `JWT_SECRET`, `MONGO_URI`, `REDIS_HOST/PORT`, `RABBITMQ_URL`, `GEMINI_API_KEY`, `CHAT_AGENT_SERVICE_URL`, `QDRANT_URL`, `SENTIMENT_BACKEND`, `LOCAL_MODEL_VARIANT`, `AGENT_BACKEND`, `CORS_ORIGINS`.

**Việc còn phải làm trước khi deploy thật:** điền domain vào `.env`, trỏ DNS, cài Caddy,
tạo tài khoản admin, và **thu hồi Gmail app password đã bị lộ**.

---

## 8. Tech stack

| Tầng | Công nghệ |
|---|---|
| Frontend | Next.js 16, React 19, KLineCharts, Socket.IO client |
| Backend Node | NestJS, TypeScript, Passport/JWT, Mongoose |
| Backend Python | FastAPI, PyTorch (TorchScript), Transformers + PEFT (LoRA) |
| Messaging | RabbitMQ (topic exchange) |
| Dữ liệu | MongoDB, Redis, Qdrant |
| LLM | Gemini (function calling, sentiment, embeddings) |
| Hạ tầng | Docker Compose, Nginx (`ip_hash`, rate limit), Caddy (HTTPS prod) |
| Monorepo | npm workspaces + Turborepo |
| Nguồn dữ liệu | Binance WebSocket & REST; Yahoo Finance, CryptoNews, Reddit |
| Thanh toán | VietQR |

---

## 9. Những điều project **không** khẳng định

- Không giao dịch độ trễ dưới mili-giây, không đặt lệnh thật.
- Chưa từng phục vụ người dùng thật; không production-ready (thiếu observability, backend tin gateway ngầm định, chưa có CI).
- Mô hình ML **không** thắng baseline; dự đoán và sentiment chỉ mang tính tham khảo, không phải lời khuyên tài chính.

### Hướng phát triển ưu tiên

1. Gateway stateless (subscription trong Redis + Socket.IO Redis adapter), bỏ `ip_hash`.
2. Health check theo tiến triển cho `collector-price`; thêm metrics/tracing/alerting.
3. Khôi phục Gemini key → export lại nhãn thật → train lại distillation, mục tiêu vượt 66.0%.
4. Sửa skew `bb_width` và chỉ dùng tín hiệu LSTM khi thắng baseline.
5. Đo latency end-to-end bằng cách chuyển tiếp event time của Binance qua collector.

---

## Tài liệu chi tiết

- [`README.md`](README.md) — giới thiệu chung
- [`docs/interview/`](docs/interview/README.md) — 7 tài liệu walkthrough toàn hệ thống (kiến trúc, realtime, AI, chất lượng, Q&A)
- [`docs/deployment.md`](docs/deployment.md) — hướng dẫn deploy
- [`infra/docker-dev-guide.md`](infra/docker-dev-guide.md) — môi trường dev bằng Docker
- `docs/sprint-*.md` — báo cáo theo sprint
