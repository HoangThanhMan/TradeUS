# 19 — Hạn chế đã biết và hướng phát triển

Một hệ thống chỉ thật sự được hiểu khi biết rõ **nó yếu ở đâu**. File này tập hợp mọi hạn chế đã biết — một phần được ghi trong tài liệu sẵn có của dự án, một phần được phát hiện khi đọc lại mã nguồn để viết bộ tài liệu này — kèm mức độ ảnh hưởng và hướng sửa.

Ký hiệu mức độ: 🔴 nghiêm trọng nếu đưa ra công khai · 🟠 nên sửa sớm · 🟡 nợ kỹ thuật.

---

## 1. Bảo mật

| # | Hạn chế | Mức | Hướng sửa |
|---|---|---|---|
| S1 | Endpoint nội bộ của user-service (tra theo email **kèm hash mật khẩu**, tra theo id) không yêu cầu xác thực | 🔴 | Xác thực giữa các service (khoá dùng chung hoặc mTLS), hoặc network policy chỉ cho gateway gọi |
| S2 | Route subscription nhận `user_id` từ client chứ không từ token → có thể đăng ký/huỷ thay người khác | 🟠 | Gateway lấy userId từ token như route hồ sơ |
| S3 | Giới hạn "VIP only" cho sentiment và dự đoán chỉ thực hiện ở giao diện | 🟠 | Gắn kiểm tra vai trò `vip`/`admin` ở gateway |
| S4 | Route chat `/api/chatbot` không yêu cầu đăng nhập → ai cũng dùng được, tốn quota LLM | 🟠 | Kiểm tra token ở route Next.js hoặc đi qua gateway; thêm rate limit riêng |
| S5 | Access và refresh token dùng chung một khoá | 🟡 | Hai khoá riêng; lưu refresh token phía server để thu hồi được |
| S6 | Không thu hồi được token khi đăng xuất | 🟡 | Danh sách đen trong Redis với TTL bằng thời hạn token |
| S7 | Token trong sessionStorage đọc được bằng JavaScript | 🟡 | Cookie HttpOnly + SameSite, kèm chống CSRF |
| S8 | CORS của Socket.IO đặt `*` trong code | 🟡 | Đọc danh sách origin từ cấu hình |
| S9 | Bí mật từng bị commit (khoá Gemini, Gmail App Password) vẫn còn trong lịch sử Git | 🔴 | Thu hồi bí mật; cân nhắc viết lại lịch sử; thêm công cụ quét bí mật trong CI |
| S10 | Giá trị JWT secret mặc định nằm trong code và file Compose dev | 🟡 | Bắt buộc cấu hình ở prod, không có giá trị mặc định |

---

## 2. Độ tin cậy và vận hành

| # | Hạn chế | Mức | Hướng sửa |
|---|---|---|---|
| R1 | WebSocket gateway giữ trạng thái trong RAM → cần `ip_hash`, restart mất đăng ký | 🟠 | Lưu đăng ký trong Redis + Socket.IO Redis adapter; sau đó dùng least-connections |
| R2 | Health của collector không đo tiến triển (từng ngừng publish mà vẫn báo khoẻ) | 🟠 | Báo thời gian từ thông điệp cuối; healthcheck thất bại nếu quá ngưỡng |
| R3 | Không có metrics, tracing, alerting | 🟠 | Prometheus + Grafana; OpenTelemetry để lần vết một sự kiện qua nhiều service |
| R4 | Thông điệp lỗi bị nack và mất, không có dead-letter queue | 🟡 | Cấu hình DLQ cho các queue bền |
| R5 | `USER_SERVICE_URL` không được khai báo cho symbol-alert-service trong Compose → không lấy được email người nhận trong Docker | 🟠 | Bổ sung biến trong file Compose |
| R6 | Cooldown kiểm tra-rồi-ghi không nguyên tử | 🟡 | Lệnh SET NX EX duy nhất |
| R7 | Không có job tự hết hạn VIP | 🟠 | Job định kỳ hạ vai trò khi quá hạn (hàm tìm VIP quá hạn đã có sẵn) |
| R8 | Duyệt VIP gồm hai thao tác không nằm trong transaction | 🟡 | Dùng transaction của MongoDB hoặc thiết kế idempotent |
| R9 | Một máy chủ duy nhất | 🟡 | Ngoài phạm vi đồ án; bước đầu là sao lưu tự động |
| R10 | Chưa thử kịch bản hàng nghìn client kết nối lại cùng lúc | 🟡 | Load test có kịch bản reconnection storm |

---

## 3. Machine learning

| # | Hạn chế | Mức | Hướng sửa |
|---|---|---|---|
| M1 | LSTM không thắng baseline (49,1% so với 50,9%) | 🔴 với tư cách tín hiệu giao dịch | Chỉ hiển thị tín hiệu khi thắng baseline; thử mục tiêu phân loại hướng, thêm dữ liệu, đánh giá walk-forward |
| M2 | `bb_width` lệch 100 lần giữa huấn luyện và phục vụ | 🟠 | Dùng cùng một hàm tính đặc trưng cho cả hai phía |
| M3 | Bộ đệm dự đoán nhận mọi tick của nến đang hình thành thay vì chỉ nến đã đóng | 🟠 | Lọc theo cờ nến đã đóng; khởi tạo bộ đệm bằng lịch sử từ Binance REST |
| M4 | Scaler được fit trên toàn bộ chuỗi (rò rỉ thống kê) | 🟡 | Fit chỉ trên tập huấn luyện |
| M5 | Lệch một nến giữa cửa sổ huấn luyện và phục vụ | 🟡 | Thống nhất cách dựng cửa sổ |
| M6 | Huấn luyện bằng dữ liệu Futures, phục vụ bằng dữ liệu Spot | 🟡 | Thống nhất nguồn |
| M7 | Distillation học từ nhãn của bộ chấm từ khoá | 🟠 | Khôi phục khoá Gemini, gán nhãn lại, huấn luyện lại; mốc phải vượt là 66,0% |
| M8 | Mô hình sentiment học được gần như không nhận ra tin trung tính | 🟠 | Trọng số lớp, nới vùng trung tính |
| M9 | Nhãn tham chiếu 50 bài là bản nháp do LLM soạn | 🟡 | Người duyệt lại nhãn; mở rộng tập đánh giá |
| M10 | Prompt sentiment chiếm ~95% token mỗi lần gọi | 🟡 | Rút gọn prompt hoặc prompt caching |
| M11 | Vòng gọi Gemini thật của chat agent chưa từng chạy đầu–cuối | 🟠 | Chạy và đánh giá khi có khoá hợp lệ |

---

## 4. Tính năng và trải nghiệm

| # | Hạn chế | Mức | Hướng sửa |
|---|---|---|---|
| F1 | Tuỳ chọn "AI prediction" trong backtest là heuristic có nhiễu ngẫu nhiên kèm thời gian chờ giả lập, không phải LSTM | 🟠 | Gọi prediction-service trên dữ liệu lịch sử, hoặc đổi tên/ghi rõ là bộ lọc heuristic, bỏ thời gian chờ giả |
| F2 | Backtest chỉ lấy tối đa 1.000 nến mỗi lần | 🟡 | Phân trang nhiều request |
| F3 | Backtest tự sinh dữ liệu giả khi gọi Binance lỗi mà không báo rõ | 🟠 | Hiện thông báo lỗi thay vì dữ liệu giả, hoặc đánh dấu rõ |
| F4 | Backtest không tính phí và trượt giá | 🟡 | Thêm tham số phí/trượt giá |
| F5 | Xác nhận thanh toán VIP thủ công | 🟡 | Webhook ngân hàng/cổng thanh toán khi có điều kiện |
| F6 | Không đo được độ trễ đầu–cuối từ Binance | 🟡 | Chuyển tiếp event time gốc qua collector |

---

## 5. Nợ kỹ thuật trong mã nguồn

| # | Hạn chế | Hướng sửa |
|---|---|---|
| D1 | Hai schema khác nhau cùng trỏ vào collection `qr_configs` | Giữ một schema |
| D2 | Schema và repository `payments`, `QrCodeService` tự dựng VietQR chưa được dùng | Nối vào luồng hoặc xoá |
| D3 | Client Binance Futures và phần publish lịch sử trong collector không được dùng | Nối vào (để khởi tạo bộ đệm) hoặc xoá |
| D4 | Consumer giá trong sentiment-service nghe exchange tên `price.exchange` không ai publish | Xoá hoặc đổi sang `tradex.prices` nếu cần |
| D5 | ~490 cảnh báo ESLint ở user-service | Thêm kiểu cho dữ liệu Mongoose, dọn dần |
| D6 | 7/11 service chưa có CI; không có integration/E2E test | Thêm dần, ưu tiên luồng cảnh báo |
| D7 | Thông điệp lỗi "need 24" trong khi ngưỡng thực là 50 | Sửa thông điệp |
| D8 | README mô tả một số điều khác mã nguồn (Futures vs Spot, TorchScript, Redis cache ở user-service, tên lớp pattern, "RabbitMQ giữ thông điệp" cho mọi queue) | Cập nhật README |
| D9 | Package dùng chung khai báo NestJS là dependency thường | Chuyển sang peer dependency |

---

## 6. Lộ trình ưu tiên đề xuất

Thứ tự dựa trên **tỉ lệ giá trị / công sức**:

1. **Sửa các lỗi cấu hình và an toàn rẻ**: thêm `USER_SERVICE_URL` cho alert-service; lấy userId từ token ở route subscription; kiểm tra vai trò VIP ở gateway; bắt đăng nhập cho chat. Mỗi việc chỉ vài dòng.
2. **Trung thực trên giao diện**: ghi rõ bộ lọc "AI" trong backtest là heuristic; báo lỗi thay vì dữ liệu giả; ẩn hoặc gắn nhãn "thử nghiệm" cho tín hiệu LSTM.
3. **Sửa đường dữ liệu dự đoán**: bộ đệm chỉ nhận nến đã đóng, khởi tạo từ lịch sử; sửa `bb_width`; đánh giá lại.
4. **Health check theo tiến triển** cho collector; thêm metrics cơ bản.
5. **Gateway stateless** (Redis adapter), bỏ `ip_hash`.
6. **Khôi phục khoá Gemini** → gán nhãn thật → huấn luyện lại distillation; chạy thật vòng gọi Gemini của agent.
7. **Mở rộng kiểm thử**: integration test cho luồng cảnh báo, contract test cho định dạng thông điệp, E2E cho đăng nhập và biểu đồ.
8. **Đo độ trễ đầu–cuối** bằng cách chuyển tiếp event time của Binance.

---

## 7. Những điều dự án không nên tuyên bố
- Không giao dịch độ trễ dưới mili-giây; không đặt lệnh thật.
- Chưa phục vụ người dùng thật; chưa sẵn sàng production (thiếu observability, các service tin gateway ngầm định, CI chưa phủ hết).
- Mô hình ML không thắng baseline; dự đoán và sentiment chỉ để tham khảo, không phải lời khuyên tài chính.
- 1.000 client đồng thời là mức đã thử trên một máy, không phải giới hạn đã chứng minh.
