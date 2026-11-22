# 02 — Kiến thức nền tảng

File này dành cho người mới. Mỗi khái niệm được giải thích ngắn gọn, kèm **"Trong TradeUS"** để thấy khái niệm đó xuất hiện ở đâu trong dự án. Nếu đã quen với lập trình web và hệ thống phân tán, có thể đọc lướt.

---

## Phần A — Kiến thức về thị trường

### A1. Cặp giao dịch (symbol)
Một cặp giao dịch cho biết đồng nào được đổi lấy đồng nào. `BTCUSDT` nghĩa là giá Bitcoin tính bằng USDT (một stablecoin gần như bằng 1 USD).

*Trong TradeUS*: mặc định theo dõi 5 cặp BTCUSDT, ETHUSDT, BNBUSDT, SOLUSDT, XRPUSDT. Yahoo Finance dùng kiểu ký hiệu khác (`BTC-USD`), nên hệ thống có bước chuẩn hoá về dạng `BTCUSDT`.

### A2. Nến (candlestick) và OHLCV
Giá trong một khoảng thời gian được tóm tắt thành một "cây nến" với năm con số:
- **O**pen: giá mở cửa đầu khoảng;
- **H**igh: giá cao nhất;
- **L**ow: giá thấp nhất;
- **C**lose: giá đóng cửa cuối khoảng;
- **V**olume: khối lượng giao dịch trong khoảng.

Một nến **đang hình thành** (chưa hết khoảng thời gian) liên tục thay đổi giá Close/High/Low. Một nến **đã đóng** thì cố định.

*Trong TradeUS*: mọi dữ liệu giá đều ở dạng OHLCV. Binance gửi kèm cờ "nến đã đóng chưa", và collector chuyển tiếp cờ này.

### A3. Khung thời gian (interval / timeframe)
Độ dài của một nến: 1 giây (1s), 1 phút (1m), 1 giờ (1h), 1 ngày (1d)…

*Trong TradeUS*: collector lấy 9 khung từ Binance (1m, 5m, 15m, 30m, 1h, 2h, 4h, 1d, 1w) và tự dựng nến 1 giây từ dữ liệu từng giao dịch.

### A4. Chỉ báo kỹ thuật
Các phép tính trên chuỗi giá để gợi ý xu hướng:
- **MA/SMA/EMA**: trung bình giá trong N nến (EMA ưu tiên nến gần hơn).
- **RSI**: chỉ số sức mạnh tương đối, 0–100; trên 70 thường gọi là "quá mua", dưới 30 là "quá bán".
- **MACD**: hiệu giữa hai EMA nhanh/chậm, dùng để phát hiện đổi xu hướng.
- **Bollinger Bands**: dải trên/dưới cách đường trung bình 2 độ lệch chuẩn; độ rộng dải phản ánh mức biến động.

*Trong TradeUS*: dùng ở ba nơi — vẽ trên biểu đồ, làm đặc trưng đầu vào cho mô hình LSTM, và làm điều kiện trong backtest.

### A5. Sentiment (cảm xúc thị trường)
Đánh giá một tin tức mang tính tích cực hay tiêu cực với giá. Trong dự án được biểu diễn bằng một số thực từ −1 (rất tiêu cực) đến +1 (rất tích cực), kèm một nhãn cảm xúc.

### A6. Backtest
Chạy thử một chiến lược giao dịch trên dữ liệu quá khứ để xem nếu áp dụng thì lãi lỗ ra sao. Backtest tốt không đảm bảo tương lai tốt, nhưng backtest tệ là dấu hiệu rõ ràng nên bỏ chiến lược.

---

## Phần B — Kiến thức về mạng và giao tiếp

### B1. Mô hình client – server
Trình duyệt (client) gửi yêu cầu, máy chủ (server) xử lý và trả lời. Toàn bộ frontend TradeUS là client; mọi service backend là server.

### B2. HTTP và REST
HTTP là giao thức hỏi–đáp: client gửi một request (phương thức GET, POST, PUT, DELETE…), server trả một response kèm mã trạng thái (200 thành công, 400 dữ liệu sai, 401 chưa đăng nhập, 403 không đủ quyền, 404 không tìm thấy, 500 lỗi server, 502/503 dịch vụ phía sau không sẵn sàng). REST là phong cách thiết kế API theo "tài nguyên" (ví dụ `/users/:id`).

*Trong TradeUS*: đăng nhập, hồ sơ, VIP, lấy dự đoán, lấy sentiment… đều là REST qua API Gateway với tiền tố `/api/v1`.

**Hạn chế của HTTP**: chỉ client mới chủ động hỏi. Muốn biết giá mới, client phải hỏi liên tục (polling) — tốn tài nguyên và vẫn trễ.

### B3. WebSocket
Một kết nối hai chiều được giữ mở lâu dài. Sau khi kết nối, **server có thể chủ động đẩy** dữ liệu xuống client bất cứ lúc nào. Rất phù hợp cho giá realtime.

### B4. Socket.IO
Thư viện xây trên WebSocket, bổ sung:
- tự động kết nối lại khi rớt mạng;
- dự phòng sang HTTP long-polling nếu WebSocket bị chặn;
- **namespace**: chia một server thành nhiều "kênh logic" (ví dụ `/prices`, `/sentiment`, `/alerts`);
- **room**: nhóm các client lại để gửi tin cho cả nhóm (ví dụ mọi người đang xem `BTCUSDT:1m`).

*Trong TradeUS*: dùng Socket.IO cho ba namespace giá, sentiment, cảnh báo (file 08).

### B5. Server-Sent Events (SSE)
Server giữ một response HTTP mở và gửi dần từng mẩu dữ liệu theo định dạng văn bản đơn giản. Chỉ một chiều (server → client), nhẹ hơn WebSocket, đi qua proxy dễ dàng.

*Trong TradeUS*: câu trả lời của chat agent được stream từng cụm từ qua SSE, kết thúc bằng thông điệp `[DONE]`.

**Vì sao chat dùng SSE còn giá dùng WebSocket?** Chat là "một câu hỏi → một câu trả lời dài chảy ra dần", chỉ cần chiều server → client, nên SSE là đủ và đơn giản. Giá thì client cần gửi lệnh đăng ký/huỷ đăng ký symbol liên tục trong khi server đẩy dữ liệu, nên cần kênh hai chiều lâu dài là WebSocket.

### B6. JSON
Định dạng văn bản để trao đổi dữ liệu có cấu trúc (đối tượng, mảng, số, chuỗi). Mọi thông điệp REST, WebSocket, RabbitMQ trong dự án đều là JSON.

### B7. CORS
Trình duyệt chặn trang web ở tên miền A gọi API ở tên miền B, trừ khi server B cho phép rõ ràng. Cơ chế cho phép đó gọi là CORS.

*Trong TradeUS*: API Gateway và WebSocket gateway đọc danh sách tên miền được phép từ biến `CORS_ORIGINS`.

---

## Phần C — Kiến thức về bảo mật

### C1. Băm mật khẩu (hashing) và bcrypt
Không bao giờ lưu mật khẩu dạng gốc. Thay vào đó lưu "dấu vân tay" một chiều của mật khẩu. **bcrypt** là thuật toán băm được thiết kế cố ý chậm và có "muối" (salt) ngẫu nhiên, khiến việc dò mật khẩu hàng loạt rất tốn kém.

*Trong TradeUS*: mật khẩu được băm bằng bcrypt với 10 vòng (salt rounds).

### C2. JWT (JSON Web Token)
Một chuỗi gồm ba phần: header, payload (thông tin như userId, email, role, thời điểm hết hạn) và chữ ký. Server ký bằng một khoá bí mật; bất kỳ service nào biết khoá đó đều **tự kiểm tra được** token mà không cần hỏi cơ sở dữ liệu.

- **Access token**: sống ngắn (15 phút), gửi kèm mọi request.
- **Refresh token**: sống dài (7 ngày), chỉ dùng để xin access token mới.

*Trong TradeUS*: chi tiết ở file 06.

### C3. Xác thực và phân quyền
- **Xác thực (authentication)**: "bạn là ai?" — kiểm tra email/mật khẩu hoặc token.
- **Phân quyền (authorization)**: "bạn được làm gì?" — kiểm tra role có đủ quyền vào route này không.

### C4. Rate limiting
Giới hạn số request mỗi client được gửi trong một khoảng thời gian, để chống lạm dụng hoặc tấn công làm quá tải.

*Trong TradeUS*: Nginx giới hạn mỗi IP 10 request/giây (cho phép dồn tối đa 20) và tối đa 50 kết nối đồng thời vào đường WebSocket.

---

## Phần D — Kiến thức về kiến trúc hệ thống

### D1. Monolith và microservices
- **Monolith**: toàn bộ ứng dụng là một chương trình duy nhất. Dễ bắt đầu, nhưng khó mở rộng từng phần và một lỗi có thể làm sập tất cả.
- **Microservices**: chia thành nhiều service nhỏ, mỗi cái làm một việc, chạy độc lập, giao tiếp qua mạng. Linh hoạt hơn, nhưng phức tạp hơn khi vận hành.

### D2. API Gateway
Một service đứng trước các service khác, là "cửa chính" cho mọi request REST. Nó lo những việc chung như kiểm tra token, định tuyến request tới đúng service phía sau.

### D3. Message broker và mô hình publish/subscribe
Một trung gian nhận thông điệp từ bên gửi (**publisher/producer**) và chuyển cho bên nhận (**subscriber/consumer**). Bên gửi không cần biết ai nhận, bên nhận không cần biết ai gửi. **RabbitMQ** là một message broker.

Các khái niệm của RabbitMQ (giải thích kỹ ở file 09):
- **Exchange**: nơi nhận thông điệp và quyết định chuyển đi đâu.
- **Queue**: hàng đợi chứa thông điệp chờ consumer xử lý.
- **Routing key**: "nhãn địa chỉ" gắn trên thông điệp, ví dụ `price.btcusdt`.
- **Binding**: luật nối queue với exchange, ví dụ "queue này nhận mọi thông điệp có nhãn khớp `price.#`".

### D4. Kiến trúc hướng sự kiện (event-driven)
Các service phản ứng với **sự kiện** ("có giá mới", "có tin sentiment mạnh") thay vì gọi trực tiếp lẫn nhau. Thêm một service mới quan tâm sự kiện đó chỉ cần đăng ký nghe, không phải sửa service phát sự kiện.

### D5. Cơ sở dữ liệu NoSQL dạng document
**MongoDB** lưu dữ liệu dưới dạng "document" giống JSON, nhóm trong các "collection". Không bắt buộc mọi document có cùng cấu trúc, rất tiện khi schema còn thay đổi nhiều. **Index** giúp tìm kiếm nhanh theo một trường (giống mục lục sách).

### D6. Cache và kho key–value trong bộ nhớ
**Redis** lưu cặp khoá–giá trị trong RAM, đọc ghi cực nhanh, hỗ trợ **TTL** (tự xoá khoá sau N giây).

*Trong TradeUS*: Redis dùng cho **cooldown cảnh báo** — tạo một khoá có TTL; còn khoá nghĩa là còn trong thời gian chờ.

### D7. Vector database và embedding
Một **embedding** là một dãy số (vector) biểu diễn *ý nghĩa* của một đoạn văn. Hai đoạn có nghĩa gần nhau thì vector gần nhau. **Vector database** (như **Qdrant**) lưu các vector và tìm nhanh "những vector gần nhất" với một vector truy vấn — tức là **tìm kiếm theo nghĩa** thay vì theo từ khoá.

*Trong TradeUS*: tin tức được chuyển thành embedding và lưu trong Qdrant để chat agent tìm bài liên quan (file 13).

### D8. Reverse proxy và load balancer
- **Reverse proxy**: một server đứng trước, nhận mọi request từ internet rồi chuyển vào service phù hợp bên trong.
- **Load balancer**: chia request cho nhiều bản sao của cùng một service.
- **Sticky session**: đảm bảo cùng một client luôn được chuyển về cùng một bản sao (cần khi bản sao giữ trạng thái của client trong bộ nhớ).

*Trong TradeUS*: **Nginx** vừa là reverse proxy (một cổng 80 cho mọi thứ) vừa là load balancer cho hai WebSocket gateway, dùng `ip_hash` để có sticky session.

### D9. Container và Docker
Một **container** đóng gói chương trình cùng mọi thứ nó cần (thư viện, runtime) để chạy giống hệt nhau ở mọi máy. **Docker** là công cụ tạo và chạy container. **Docker Compose** khai báo nhiều container cùng lúc trong một file, kèm mạng, ổ đĩa, thứ tự khởi động.

### D10. Healthcheck
Một endpoint (thường là `/health`) để hệ thống điều phối hỏi "service còn sống không?". Docker dùng nó để đánh dấu container khoẻ/không khoẻ và quyết định thứ tự khởi động.

---

## Phần E — Kiến thức về AI/ML (mức nhập môn)

### E1. Mô hình học máy, huấn luyện và suy luận
- **Huấn luyện (training)**: cho mô hình xem nhiều ví dụ để nó học quy luật.
- **Suy luận (inference/serving)**: dùng mô hình đã học để dự đoán trên dữ liệu mới.

### E2. Tập train / test và baseline
- Chia dữ liệu thành phần để học (train) và phần để kiểm tra (test) mà mô hình chưa từng thấy.
- **Baseline**: một cách dự đoán "ngây thơ" (ví dụ luôn đoán giá không đổi). Mô hình chỉ có giá trị nếu **tốt hơn baseline**.

### E3. LSTM
Một loại mạng nơ-ron hồi quy chuyên xử lý **chuỗi** (dữ liệu có thứ tự thời gian), có cơ chế "cổng" để nhớ thông tin quan trọng qua nhiều bước. Chi tiết ở file 12.

### E4. LLM, prompt và function calling
- **LLM (Large Language Model)**: mô hình ngôn ngữ lớn như Gemini, nhận văn bản (prompt) và sinh văn bản.
- **Function calling / tool calling**: LLM được cung cấp danh sách "công cụ" kèm mô tả; thay vì trả lời ngay, nó có thể yêu cầu gọi một công cụ với tham số cụ thể, nhận kết quả rồi mới trả lời.

### E5. RAG (Retrieval-Augmented Generation)
Trước khi LLM trả lời, hệ thống **tìm** (retrieve) tài liệu liên quan rồi **đưa vào** prompt để LLM dựa vào đó mà viết. Giúp câu trả lời bám vào dữ liệu thật thay vì "bịa" từ trí nhớ.

### E6. Fine-tuning, LoRA và distillation
- **Fine-tuning**: huấn luyện tiếp một mô hình có sẵn trên dữ liệu riêng.
- **LoRA**: kỹ thuật fine-tune chỉ thêm một lượng nhỏ tham số (vài phần nghìn), rẻ và nhanh hơn huấn luyện toàn bộ.
- **Distillation (chưng cất)**: dùng một mô hình lớn ("thầy") gán nhãn dữ liệu, rồi huấn luyện mô hình nhỏ ("trò") bắt chước. Mục tiêu: có mô hình nhỏ, rẻ, nhanh mà chất lượng gần bằng mô hình lớn.

---

## Phần F — Kiến thức về tổ chức mã nguồn

### F1. Monorepo
Nhiều dự án (frontend, nhiều service, thư viện dùng chung) nằm chung **một** repository Git. Dễ chia sẻ code và đổi đồng bộ nhiều nơi trong một commit.

### F2. CI (Continuous Integration)
Mỗi lần đẩy code lên, một hệ thống tự động (ở đây là **GitHub Actions**) chạy lint và test. Lỗi bị phát hiện ngay thay vì lộ ra lúc demo.

### F3. Lint
Công cụ đọc mã nguồn để phát hiện lỗi tiềm ẩn và vi phạm quy ước (ESLint cho TypeScript, Ruff cho Python).

---

Sau khi nắm các khái niệm trên, file [03 — Kiến trúc tổng thể](03-kien-truc-tong-the.md) sẽ ghép chúng thành bức tranh của TradeUS.
