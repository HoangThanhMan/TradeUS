# Bộ tài liệu kiến thức dự án TradeUS

Bộ tài liệu này giải thích **toàn bộ kiến thức** nằm trong dự án TradeUS (còn gọi là USTrading / tradex): từ những khái niệm nền tảng nhất cho người mới, đến kiến trúc hệ thống, từng service, phần AI, triển khai và những điểm yếu đã biết. Tài liệu **không trình bày code** — mục tiêu là hiểu *hệ thống làm gì, làm như thế nào, và vì sao lại chọn cách đó*.

Mọi mô tả trong đây được đối chiếu trực tiếp với mã nguồn hiện tại của repo. Khi mã nguồn khác với README hoặc các tài liệu cũ, tài liệu này ghi theo mã nguồn và nói rõ chỗ khác biệt.

---

## Cách đọc

Các file được đánh số theo thứ tự **từ cơ bản đến nâng cao**. Người mới nên đọc lần lượt. Người đã có nền tảng có thể nhảy thẳng vào phần mình cần.

| Cấp độ | Nên đọc | Mục tiêu sau khi đọc |
|---|---|---|
| **Cơ bản** | 01 → 04 | Biết dự án làm gì, nắm các khái niệm mạng, dữ liệu, bảo mật cơ bản, hiểu bức tranh kiến trúc và lý do chọn công nghệ |
| **Trung cấp** | 05 → 10 | Hiểu từng khối backend: monorepo, xác thực, gateway, tầng realtime, RabbitMQ, cơ sở dữ liệu |
| **Nâng cao** | 11 → 15 | Hiểu các thành phần AI (sentiment, LSTM, chat agent), luồng cảnh báo, và frontend |
| **Chuyên sâu** | 16 → 22 | Triển khai, kiểm thử, design pattern, hạn chế, hướng phát triển, thuật ngữ, câu hỏi ôn tập |

---

## Mục lục

### Phần I — Nền tảng
1. [Tổng quan dự án](01-tong-quan.md) — dự án là gì, ai dùng, có những tính năng gì, phạm vi và giới hạn.
2. [Kiến thức nền tảng](02-kien-thuc-nen-tang.md) — các khái niệm cần biết trước: HTTP, WebSocket, SSE, JWT, message broker, NoSQL, cache, container, reverse proxy, dữ liệu nến giá.
3. [Kiến trúc tổng thể](03-kien-truc-tong-the.md) — ba phiên bản kiến trúc, danh sách service, ba luồng dữ liệu chính, vì sao chọn microservices hướng sự kiện.
4. [Công nghệ và lý do lựa chọn](04-cong-nghe-va-ly-do.md) — từng công nghệ được dùng, nó thay thế cho cái gì, vì sao chọn nó.

### Phần II — Backend
5. [Monorepo và thư viện dùng chung](05-monorepo-va-thu-vien-dung-chung.md) — npm workspaces, Turborepo, bốn package dùng chung.
6. [Xác thực và phân quyền](06-xac-thuc-phan-quyen.md) — đăng ký, đăng nhập, access/refresh token, vai trò, guard, mô hình tin cậy.
7. [API Gateway và User Service](07-api-gateway-va-user-service.md) — định tuyến, proxy, quản lý người dùng, quy trình VIP, thanh toán VietQR.
8. [Tầng realtime: từ Binance đến trình duyệt](08-tang-realtime.md) — collector, WebSocket gateway, room, cân bằng tải, số liệu đo được.
9. [RabbitMQ chuyên sâu](09-rabbitmq-chuyen-sau.md) — exchange, queue, routing key, ack, prefetch, TTL, các lựa chọn bền vững/không bền vững.
10. [Dữ liệu và lưu trữ](10-du-lieu-va-luu-tru.md) — MongoDB, Redis, Qdrant: lưu gì, ở đâu, vì sao.

### Phần III — AI và tính năng
11. [Phân tích sentiment tin tức](11-phan-tich-sentiment.md) — thu thập tin, chấm điểm bằng Gemini/mô hình cục bộ, fine-tune LoRA và kết quả đánh giá.
12. [Dự đoán giá bằng LSTM](12-du-doan-gia-lstm.md) — chuỗi thời gian, log return, cửa sổ trượt, LSTM, huấn luyện, phục vụ, đánh giá trung thực.
13. [Chat agent: tool calling và RAG](13-chat-agent-rag.md) — LLM gọi công cụ, tìm kiếm ngữ nghĩa trên vector database, streaming SSE.
14. [Cảnh báo, đăng ký theo dõi và email](14-canh-bao-email-subscription.md) — luồng cảnh báo đầu-cuối, cooldown, chiến lược gửi mail.
15. [Frontend Next.js](15-frontend.md) — các trang, biểu đồ, kết nối realtime, xác thực phía client, công cụ backtest.

### Phần IV — Vận hành và đánh giá
16. [Triển khai và vận hành](16-trien-khai-van-hanh.md) — Docker, Compose dev/prod, healthcheck, Nginx, HTTPS, biến môi trường.
17. [Chất lượng: kiểm thử, CI và bài học từ bug](17-chat-luong-kiem-thu-ci.md) — chiến lược test, GitHub Actions, các lỗi đáng nhớ.
18. [Design pattern trong dự án](18-design-patterns.md) — mẫu thiết kế nào, dùng ở đâu, giải quyết vấn đề gì.
19. [Hạn chế đã biết và hướng phát triển](19-han-che-va-huong-phat-trien.md) — điểm yếu về bảo mật, độ tin cậy, ML và lộ trình cải thiện.
20. [Từ điển thuật ngữ](20-tu-dien-thuat-ngu.md) — giải nghĩa ngắn các thuật ngữ xuất hiện trong bộ tài liệu.
21. [Câu hỏi ôn tập](21-cau-hoi-on-tap.md) — câu hỏi tự kiểm tra từ dễ đến khó, kèm gợi ý trả lời.
22. [Kiến thức đằng sau từng dòng CV](22-kien-thuc-trong-cv.md) — giải thích từng gạch đầu dòng TradeUS trong CV, chỗ CV viết gọn hơn sự thật, và 83 câu hỏi phỏng vấn từ cơ bản đến nâng cao.

---

## Nguyên tắc của bộ tài liệu

- **Mỗi lựa chọn đều có lý do.** Mỗi phần cố gắng trả lời ba câu: *dùng cái gì*, *thay vì cái gì*, *vì sao*. Khi một lựa chọn có cái giá phải trả (trade-off), tài liệu nói rõ cái giá đó.
- **Số liệu phải có nguồn.** Các con số (độ trễ, độ chính xác mô hình…) lấy từ báo cáo đánh giá trong repo; tài liệu nói rõ chúng được đo trong điều kiện nào.
- **Trung thực về giới hạn.** Dự án là đồ án học thuật, chưa phục vụ người dùng thật, không đặt lệnh giao dịch, và các mô hình ML chưa vượt được baseline. Tài liệu không phóng đại những điều này.

## Tài liệu liên quan có sẵn trong repo

- `README.md` ở thư mục gốc — giới thiệu chung (tiếng Anh).
- `docs/interview/` — bộ tài liệu ôn phỏng vấn (tiếng Anh).
- `docs/deployment.md` — hướng dẫn deploy chi tiết từng bước.
- `services/prediction-service/eval/report.md` — báo cáo đánh giá mô hình LSTM.
- `services/sentiment-service/training/report.md` — báo cáo đánh giá mô hình sentiment.
- `infra/docker-dev-guide.md` — hướng dẫn môi trường dev bằng Docker.
