# 18 — Design pattern trong dự án

Design pattern là **giải pháp đã được đặt tên cho một vấn đề thiết kế lặp đi lặp lại**. Biết tên pattern giúp đọc code nhanh hơn ("à, đây là Strategy") và trao đổi trong nhóm dễ hơn. Mỗi mục dưới đây trả lời: pattern là gì, dùng ở đâu, giải quyết vấn đề gì.

---

## 1. Pattern ở cấp kiến trúc

### 1.1. API Gateway
- **Là gì**: một điểm vào duy nhất đứng trước các service.
- **Ở đâu**: `api-gateway`.
- **Giải quyết**: không phải lặp logic xác thực ở mỗi service; client chỉ cần biết một địa chỉ; service phía sau đổi địa chỉ mà client không biết.

### 1.2. Publish/Subscribe (Observer ở cấp hệ thống)
- **Là gì**: bên phát sự kiện không biết bên nhận; bên nhận tự đăng ký.
- **Ở đâu**: RabbitMQ topic exchange cho giá, sentiment, cảnh báo, email.
- **Giải quyết**: thêm bên nhận mới không phải sửa bên phát; một bên nhận chết không ảnh hưởng bên phát.

### 1.3. Database per Service
- **Ở đâu**: mỗi service một database logic trong MongoDB (file 10).
- **Giải quyết**: đổi schema một service không phá service khác.

### 1.4. Graceful Degradation / Fallback
- **Là gì**: khi phụ thuộc lỗi, hệ thống giảm chất lượng thay vì ngừng hoạt động.
- **Ở đâu**: sentiment (Gemini → mô hình cục bộ → từ khoá), chat agent (Gemini → planner theo luật), embedding (Gemini → cục bộ), công cụ của agent trả lỗi thay vì ném ngoại lệ.
- **Điểm quan trọng**: dự án luôn **ghi lại** việc đã fallback (trường `backend`, trace, `/health`). Fallback âm thầm là một bug.

### 1.5. Health Check API
- **Ở đâu**: bộ `/health`, `/ready`, `/live` ở mọi service Python; `/health` ở gateway và Nginx.
- **Giải quyết**: hệ điều phối (Docker) biết service nào khoẻ để sắp xếp khởi động và khởi động lại.

---

## 2. Pattern khởi tạo (creational)

### 2.1. Singleton
- **Là gì**: chỉ có một thể hiện của một lớp trong toàn chương trình.
- **Ở đâu**: lớp kết nối Redis trong package `database`; kết nối RabbitMQ, publisher, consumer ở các service Python; bộ quản lý mô hình LSTM; bộ embedding và client Qdrant trong chat-agent.
- **Giải quyết**: kết nối và mô hình rất đắt để tạo — tạo một lần, dùng chung. Bug health check của chat-agent (tạo client Qdrant thứ hai) là ví dụ về hậu quả khi phá vỡ Singleton.

### 2.2. Factory
- **Là gì**: một hàm/lớp quyết định tạo đối tượng loại nào dựa trên tham số.
- **Ở đâu**: chọn chiến lược email theo cấu hình; chọn bộ embedding (Gemini/cục bộ); module động `forRoot(...)` của NestJS tạo các provider xác thực từ cấu hình.
- **Giải quyết**: nơi dùng không cần biết chi tiết tạo đối tượng.

### 2.3. Lưu ý về README
Bảng design pattern trong README gốc nhắc tới các lớp `PaymentFactory`, `MonthlyPayment`/`YearlyPayment`, `UserBuilder`, `PaymentBuilder` và `BinanceKlineAdapter`. Trong mã nguồn hiện tại **không có lớp nào mang các tên này**. Ý tưởng tương ứng vẫn tồn tại dưới dạng khác (ví dụ việc chuẩn hoá dữ liệu Binance nằm ngay trong client kline của collector, việc tính hạn VIP tháng/năm nằm trong admin service), nên file này mô tả pattern theo mã thực tế.

---

## 3. Pattern cấu trúc (structural)

### 3.1. Adapter
- **Là gì**: chuyển giao diện của một thứ sang giao diện mà phần còn lại mong đợi.
- **Ở đâu**: collector chuẩn hoá dữ liệu kline/aggTrade thô của Binance thành thông điệp giá chung; logger adapter để `amqp-client` dùng được cả pino lẫn logger NestJS; chuẩn hoá symbol Yahoo (`BTC-USD`) về `BTCUSDT`; bộ dựng lại RobustScaler từ tham số đã lưu.
- **Giải quyết**: consumer không phụ thuộc định dạng của nguồn ngoài; đổi nguồn chỉ cần đổi adapter.

### 3.2. Facade
- **Là gì**: một giao diện đơn giản che giấu một hệ thống con phức tạp.
- **Ở đâu**: `AuthService` của gateway cung cấp `login`, `register`, `refreshTokens`, `getProfile` — che giấu việc gọi user-service, so sánh bcrypt, ký JWT. `ProxyService` che giấu việc ghép URL, lọc header, chuyển đổi lỗi.
- **Giải quyết**: controller chỉ gọi một hàm.

### 3.3. Repository
- **Là gì**: một lớp đóng gói toàn bộ truy cập dữ liệu; nghiệp vụ không làm việc trực tiếp với DB.
- **Ở đâu**: `AbstractRepository` dùng chung và các repository của user, QR config, payment; `SentimentRepository` ở sentiment-service.
- **Giải quyết**: đổi cách lưu hoặc giả lập DB khi test chỉ cần thay repository.

### 3.4. Proxy (cấp ứng dụng)
- **Ở đâu**: các controller proxy của gateway; route `/api/chatbot` của Next.js chuyển tiếp sang chat-agent.
- **Giải quyết**: kiểm soát truy cập, giấu địa chỉ nội bộ, giữ nguyên hợp đồng API cũ.

---

## 4. Pattern hành vi (behavioral)

### 4.1. Strategy
- **Là gì**: định nghĩa một họ thuật toán có cùng giao diện, chọn cái nào lúc chạy.
- **Ở đâu**:
  - Email: console hoặc SMTP (file 14).
  - Backend sentiment: Gemini, cục bộ (base/student), mock.
  - Backend agent: Gemini hoặc planner theo luật.
  - Guard của NestJS: `JwtAuthGuard`, `RolesGuard`… đều cài cùng interface `CanActivate`.
- **Giải quyết**: thêm cách làm mới không sửa nơi dùng; dev và prod dùng chiến lược khác nhau.

### 4.2. Template Method
- **Là gì**: lớp cha định nghĩa khung thuật toán; lớp con chỉ cài các bước riêng.
- **Ở đâu**: Passport strategy — lớp cha lo đọc thông tin xác thực, gọi `validate`, gắn người dùng vào request; `JwtStrategy` và `LocalStrategy` chỉ cài phần `validate`. `AmqpConnection` định nghĩa vòng đời kết nối và một "hook" sau khi kết nối lại; `AmqpConsumer` ghi đè hook đó để khôi phục subscription.

### 4.3. Observer (cấp tiến trình)
- **Ở đâu**: trong ws-gateway, consumer RabbitMQ giữ một tập các handler; các gateway (giá, sentiment, cảnh báo) đăng ký handler và nhận hàm huỷ đăng ký. Collector đăng ký callback với client Binance.
- **Giải quyết**: phần nhận dữ liệu từ broker không cần biết ai dùng dữ liệu.

### 4.4. Chain of Responsibility (dạng lỏng)
- **Ở đâu**: chuỗi quyết định backend sentiment: thử cách này, không được thì chuyển cách tiếp theo.

---

## 5. Pattern của framework

### 5.1. Dependency Injection
- **Là gì**: đối tượng nhận các phụ thuộc từ bên ngoài (qua constructor) thay vì tự tạo.
- **Ở đâu**: toàn bộ NestJS (service nhận repository, config, HTTP client qua constructor); `SentimentService` nhận repository tuỳ chọn để test thay được.
- **Giải quyết**: dễ thay thế, dễ test, giảm ràng buộc.

### 5.2. Decorator (theo nghĩa metadata)
- **Ở đâu**: `@Public()`, `@Roles(...)`, `@CurrentUser()`, `@Controller`, `@Get`… gắn metadata lên route; guard đọc metadata đó.
- **Giải quyết**: khai báo quyền ngay cạnh route, dễ đọc.

### 5.3. DTO + Validation Pipe
- **Ở đâu**: các DTO dùng chung trong `shared-types` với luật kiểm tra; `ValidationPipe` toàn cục.
- **Giải quyết**: dữ liệu sai bị chặn ở cửa, nghiệp vụ không phải tự kiểm tra.

---

## 6. Bảng tổng hợp

| Pattern | Vị trí tiêu biểu | Vấn đề giải quyết |
|---|---|---|
| API Gateway | api-gateway | Một cửa vào, xác thực tập trung |
| Pub/Sub | RabbitMQ | Tách bên phát và bên nhận |
| Database per service | MongoDB | Ranh giới dữ liệu |
| Fallback | Sentiment, agent, embedding | Không ngừng hoạt động khi phụ thuộc lỗi |
| Singleton | Kết nối, mô hình | Tài nguyên đắt tạo một lần |
| Factory | Email sender, embedder, module auth | Tách việc tạo khỏi việc dùng |
| Adapter | Collector, logger, symbol | Cô lập định dạng ngoài |
| Facade | AuthService, ProxyService | Giao diện đơn giản |
| Repository | AbstractRepository, SentimentRepository | Tách nghiệp vụ khỏi DB |
| Strategy | Email, backend sentiment/agent, guard | Thay thuật toán lúc chạy |
| Template Method | Passport strategy, AmqpConnection | Khung chung, bước riêng |
| Observer | Handler của consumer trong ws-gateway | Phân phối sự kiện trong tiến trình |
| Dependency Injection | NestJS | Dễ thay, dễ test |
