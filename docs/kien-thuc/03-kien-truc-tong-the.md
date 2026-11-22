# 03 — Kiến trúc tổng thể

## 1. Ba giai đoạn tiến hoá của kiến trúc

Dự án không thiết kế microservices ngay từ đầu mà đi qua ba phiên bản. Hiểu quá trình này giúp hiểu *vì sao* kiến trúc hiện tại trông như vậy.

### Phiên bản 1 — Monolith
Frontend Next.js gọi thẳng một backend duy nhất. Phù hợp giai đoạn đầu: ít người, ít tính năng, cần ra sản phẩm nhanh.

**Vấn đề bộc lộ**: phần AI (Python, cần thư viện ML nặng) và phần web (TypeScript) khó sống chung trong một chương trình; một tác vụ nặng như gọi LLM làm chậm cả hệ thống.

### Phiên bản 2 — Microservices
Tách thành các service độc lập: User Service, Sentiment Service, Prediction Service, thêm API Gateway làm cửa chính. Các tác vụ AI chuyển sang Python.

**Vấn đề bộc lộ**: các service gọi nhau qua HTTP đồng bộ. Với dữ liệu giá — một nguồn phát, nhiều nơi cần nhận — HTTP buộc nguồn phát phải biết và gọi lần lượt từng nơi nhận; một nơi nhận chậm hay chết sẽ ảnh hưởng ngược lại nguồn phát.

### Phiên bản 3 — Microservices hướng sự kiện (hiện tại)
Bổ sung **RabbitMQ** làm xương sống truyền sự kiện, **Redis** cho trạng thái ngắn hạn, **hai WebSocket gateway** sau **Nginx** để chia tải kết nối realtime, và đóng gói toàn bộ bằng Docker.

Ảnh kiến trúc gốc nằm ở `assets/images/architecture.png`.

---

## 2. Các thành phần của hệ thống

### 2.1. Service ứng dụng (11 service)

| Service | Ngôn ngữ / framework | Cổng | Vai trò |
|---|---|---|---|
| `nginx` | Nginx | 80 | Cửa vào duy nhất; định tuyến; cân bằng tải WebSocket |
| `api-gateway` | NestJS (TypeScript) | 3001 | Xác thực JWT, phân quyền, chuyển tiếp REST tới service phía sau |
| `user-service` | NestJS | 3010 | Người dùng, vai trò, yêu cầu VIP, cấu hình QR thanh toán |
| `ws-gateway-1`, `ws-gateway-2` | NestJS + Socket.IO | 3002, 3003 | Giữ kết nối WebSocket với trình duyệt; đẩy giá, sentiment, cảnh báo |
| `collector-price` | Node.js (TypeScript) | — | Nghe Binance, chuẩn hoá dữ liệu, phát lên RabbitMQ |
| `sentiment-service` | FastAPI (Python) | 8001 | Thu thập tin tức theo lịch, chấm sentiment, lưu và phát sự kiện |
| `prediction-service` | FastAPI + PyTorch | 8002 | Giữ bộ đệm giá, chạy mô hình LSTM khi được hỏi |
| `email-service` | FastAPI | 8003 | Nhận yêu cầu gửi mail từ hàng đợi, gửi qua SMTP hoặc in ra console |
| `symbol-alert-service` | FastAPI | 8004 | Nhận cảnh báo sentiment, tìm người theo dõi, áp cooldown, yêu cầu gửi mail |
| `symbol-subscription-service` | FastAPI | 8005 | Lưu "người dùng nào theo dõi coin nào" |
| `chat-agent-service` | FastAPI | 8006 | Chat agent: gọi công cụ, tìm tin trên Qdrant, stream câu trả lời |

Hai WebSocket gateway là **hai bản sao của cùng một chương trình**, chỉ khác tên instance và cổng. Vì vậy có thể nói "11 service" (đếm gateway một lần) hoặc "12 container ứng dụng".

### 2.2. Hạ tầng

| Thành phần | Vai trò |
|---|---|
| **RabbitMQ** | Message broker, truyền sự kiện giữa các service |
| **MongoDB** | Cơ sở dữ liệu chính: người dùng, VIP, tin tức, sentiment, đăng ký theo dõi |
| **Redis** | Khoá cooldown có TTL cho cảnh báo |
| **Qdrant** | Vector database chứa embedding tin tức |
| **Next.js (web)** | Frontend, cổng 3000; ngoài giao diện còn có một route server-side `/api/chatbot` |

Ở môi trường dev, frontend chạy trực tiếp trên máy bằng `npm run dev`; ở môi trường production, frontend được đóng gói thành container `web`.

---

## 3. Ba luồng dữ liệu chính

Có thể hiểu toàn bộ hệ thống qua ba "con đường" dữ liệu đi.

### Luồng 1 — Streaming giá realtime
1. `collector-price` mở kết nối WebSocket tới Binance, nhận cập nhật nến của từng cặp/khung thời gian và từng giao dịch lẻ.
2. Collector chuẩn hoá về một định dạng chung và **publish** lên exchange `tradex.prices` với routing key `price.<symbol>`.
3. Mỗi WebSocket gateway có **hàng đợi riêng** gắn vào exchange đó, nên **cả hai** đều nhận mọi thông điệp giá.
4. Gateway gửi thông điệp xuống các trình duyệt đang ở room tương ứng (ví dụ `BTCUSDT:1m`).
5. Trình duyệt kết nối vào gateway thông qua Nginx; Nginx dùng `ip_hash` để một trình duyệt luôn gặp cùng một gateway.

### Luồng 2 — Request/response (REST)
1. Trình duyệt gửi request tới `/api/v1/...` qua Nginx.
2. Nginx chuyển vào `api-gateway`.
3. Gateway kiểm tra JWT **một lần** ở cửa, kiểm tra vai trò nếu route yêu cầu.
4. Gateway chuyển tiếp (proxy) request tới service phù hợp: user-service, sentiment-service, prediction-service hoặc symbol-subscription-service, rồi trả kết quả về.

### Luồng 3 — Chat (SSE)
1. Trình duyệt gửi câu hỏi tới `/api/chatbot`.
2. Nginx chuyển route này tới **Next.js** (không phải api-gateway — vì đây là route của Next.js).
3. Route của Next.js là một proxy mỏng, chuyển tiếp tới `chat-agent-service`.
4. Agent gọi prediction-service, sentiment-service và Qdrant làm công cụ, viết câu trả lời.
5. Câu trả lời được stream ngược về trình duyệt qua SSE.

Ngoài ba luồng trên còn có **các luồng nền**:
- **Luồng sentiment**: cứ 5 phút sentiment-service tự thu thập tin, chấm điểm, lưu MongoDB và publish kết quả lên `sentiment.exchange`; WebSocket gateway nhận và đẩy xuống trình duyệt.
- **Luồng cảnh báo**: tin có |sentiment| ≥ 0,8 sinh sự kiện cảnh báo; symbol-alert-service tìm người theo dõi, áp cooldown, đẩy yêu cầu gửi mail sang email-service và đẩy thông báo sang WebSocket gateway (file 14).

---

## 4. Vì sao chọn kiến trúc hướng sự kiện?

### 4.1. Đặc điểm của dữ liệu giá
Dữ liệu giá có **một nguồn phát** (collector) nhưng **nhiều nơi nhận không liên quan nhau** (nhiều gateway, prediction-service). Đây đúng là bài toán mà mô hình publish/subscribe giải quyết tốt nhất.

| Tiêu chí | Gọi HTTP trực tiếp | Qua RabbitMQ (topic exchange) |
|---|---|---|
| Nguồn phát có cần biết bên nhận? | Có — phải có danh sách và gọi từng nơi | Không — chỉ publish một lần |
| Thêm một bên nhận mới | Sửa code nguồn phát | Chỉ thêm một queue và binding |
| Một bên nhận chết | Nguồn phát gặp lỗi/timeout | Nguồn phát không bị ảnh hưởng |
| Bên nhận chậm | Làm chậm nguồn phát | Hàng đợi của bên đó dài ra, không chặn ai khác |

### 4.2. Ba lợi ích chính
- **Cô lập lỗi**: gateway chết không làm dừng việc thu thập giá.
- **Mở rộng độc lập**: số gateway tăng theo số người dùng; collector tăng theo số symbol. Hai thứ này không phụ thuộc nhau.
- **Áp lực ngược (backpressure)**: consumer chậm thì chỉ hàng đợi của nó dài ra.

### 4.3. Cái giá phải trả
- **Thêm một thành phần phải vận hành** (RabbitMQ) và phải theo dõi.
- **Khó debug hơn**: một sự kiện đi qua nhiều service; khi lỗi phải lần theo nhiều log.
- **Không có phản hồi trực tiếp**: publisher không biết consumer đã xử lý xong chưa. Với giá realtime điều này chấp nhận được.

### 4.4. Không phải mọi thứ đều đi qua RabbitMQ
Dự án **vẫn dùng HTTP** ở những chỗ cần câu trả lời ngay:
- trình duyệt hỏi dự đoán, sentiment, hồ sơ → REST;
- prediction-service hỏi sentiment mới nhất → HTTP;
- symbol-alert-service hỏi danh sách người theo dõi và email → HTTP;
- chat agent gọi công cụ → HTTP.

Nguyên tắc: **sự kiện "đã xảy ra" thì publish; câu hỏi "cần trả lời ngay" thì gọi HTTP.**

---

## 5. Một chi tiết kiến trúc quan trọng: fan-out ở tầng message, chia tải ở tầng kết nối

Hai WebSocket gateway đều cần **mọi** cập nhật giá, vì người xem `BTCUSDT` có thể nằm ở gateway nào cũng được. Vì vậy:

- **Mỗi gateway có queue riêng** (tên queue chứa tên instance). RabbitMQ sao chép mỗi thông điệp vào cả hai queue — đây là **fan-out**.
- Nếu hai gateway **dùng chung một queue**, RabbitMQ sẽ chia thông điệp theo kiểu luân phiên (round-robin): mỗi cập nhật chỉ tới một gateway, nghĩa là một nửa số người dùng sẽ không thấy giá đó.

Việc **chia tải** diễn ra ở tầng khác: Nginx chia **kết nối** của người dùng giữa hai gateway. Tóm lại:
- tầng message: mọi gateway nhận mọi thứ;
- tầng kết nối: mỗi người dùng chỉ nối vào một gateway.

---

## 6. Mô hình tin cậy giữa các service

API Gateway kiểm tra JWT ở cửa. Các service phía sau **tin rằng request đến từ gateway**. Một số endpoint nội bộ của user-service (ví dụ tra người dùng theo email, kèm mật khẩu đã băm) **không yêu cầu token**, vì chúng chỉ dành cho gateway và các service khác gọi.

- **Vì sao chấp nhận được**: trong cấu hình production, các service này không mở cổng ra ngoài; chúng chỉ nói chuyện trong mạng nội bộ của Docker.
- **Rủi ro**: bất kỳ ai vào được mạng nội bộ đều gọi được các endpoint đó mà không cần xác thực. Nếu hệ thống thật sự public, cần thêm xác thực giữa các service (service-to-service auth) hoặc chính sách mạng chặt hơn (file 06 và 19).

---

## 7. Tổng kết

| Quyết định | Lý do | Cái giá |
|---|---|---|
| Tách microservices | AI (Python) và web (TypeScript) có nhu cầu khác nhau; mở rộng và lỗi được cô lập | Vận hành phức tạp hơn |
| Event-driven với RabbitMQ cho giá và sentiment | Một nguồn – nhiều nơi nhận; không ràng buộc nhau | Thêm thành phần, khó lần vết |
| HTTP cho truy vấn | Cần câu trả lời ngay, đơn giản | Các service phụ thuộc trực tiếp lẫn nhau ở những chỗ này |
| API Gateway kiểm tra JWT một lần | Logic xác thực ở một chỗ | Service phía sau tin gateway ngầm định |
| Hai WebSocket gateway sau Nginx | Chia tải kết nối, chịu lỗi một instance | Trạng thái nằm trong RAM gateway → cần sticky session |
