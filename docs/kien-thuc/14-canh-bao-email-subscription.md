# 14 — Cảnh báo, đăng ký theo dõi và email

Ba service nhỏ phối hợp để thực hiện một tính năng: **"báo cho tôi khi có tin cực mạnh về coin tôi quan tâm"**. Đây là ví dụ rõ nhất trong dự án về việc kết hợp sự kiện (RabbitMQ) với truy vấn (HTTP).

---

## 1. Ba service và trách nhiệm

| Service | Trách nhiệm duy nhất |
|---|---|
| **symbol-subscription-service** | Ghi nhớ ai theo dõi coin nào |
| **symbol-alert-service** | Khi có tin mạnh: tìm người theo dõi, chặn gửi lặp, ra lệnh gửi mail, phát thông báo realtime |
| **email-service** | Nhận lệnh gửi mail từ hàng đợi và gửi; báo lại trạng thái |

**Vì sao tách ba service thay vì một?** Mỗi phần có lý do thay đổi khác nhau: đổi nhà cung cấp email chỉ chạm email-service; đổi luật cooldown chỉ chạm alert-service; đăng ký theo dõi còn được giao diện dùng độc lập (trang `/subscriptions`, nút theo dõi trên biểu đồ). Email-service cũng có thể được dùng lại cho các loại thư khác sau này.

---

## 2. Symbol Subscription Service

- Lưu cặp (user_id, symbol) trong MongoDB `tradex_subscriptions`.
- **Index duy nhất** trên cặp (user_id, symbol): đăng ký trùng bị chính cơ sở dữ liệu chặn.
- Endpoint: đăng ký, huỷ đăng ký, danh sách coin của một người, **danh sách người theo dõi một coin** (alert-service dùng), kiểm tra một người có đang theo dõi một coin không.
- Giao diện gọi qua API Gateway (`/api/v1/subscriptions`), cần đăng nhập.

---

## 3. Luồng cảnh báo đầu – cuối

1. **sentiment-service** phân tích một bài và thấy |điểm| ≥ 0,8 → publish `sentiment.alert.<SYMBOL>.<loại>` lên `sentiment.exchange`.
2. Thông điệp được sao chép vào hai nơi:
   - queue của WebSocket gateway (namespace `/sentiment`) → người đang xem bảng sentiment thấy cảnh báo ngay;
   - queue **bền** `symbol-alert.sentiment.queue` → symbol-alert-service.
3. **symbol-alert-service** nhận thông điệp, lấy symbol, điểm, tiêu đề, lý giải, link.
4. Gọi HTTP tới subscription-service lấy **danh sách user_id đang theo dõi** symbol đó.
5. Với mỗi người:
   - kiểm tra **cooldown** trong Redis (khoá `alert:cooldown:<user>:<symbol>`); còn cooldown → bỏ qua;
   - gọi user-service (endpoint nội bộ) lấy **email** của người đó (có cache trong bộ nhớ để không hỏi lại);
   - soạn email HTML tiếng Việt (tiêu đề cảnh báo TÍCH CỰC/TIÊU CỰC, tiêu đề bài, phân tích, điểm, link bài gốc);
   - publish yêu cầu gửi mail `email.send.alert` lên `email.exchange` (thông điệp persistent);
   - đặt cooldown với TTL.
6. Sau vòng lặp, publish **thông báo realtime** `alert.notification.<symbol>` lên `alert.exchange`, kèm số người đã được báo. (Kể cả khi không có ai theo dõi, thông báo vẫn được phát với số người = 0 để hiển thị trên giao diện.)
7. **WebSocket gateway** (namespace `/alerts`) nhận và đẩy cho người đang online: vào room của symbol và room toàn cục.
8. **email-service** lấy yêu cầu từ `email.send.queue` (bền), gửi mail, rồi publish trạng thái "sent" hoặc "failed" lên `alert.exchange` với key `alert.email.status`.
9. Gateway đẩy trạng thái gửi mail vào room toàn cục; chuông thông báo trên giao diện cập nhật.

### Vì sao chỗ này dùng sự kiện, chỗ kia dùng HTTP
| Bước | Kiểu | Lý do |
|---|---|---|
| sentiment → alert | Sự kiện | Sentiment-service không cần biết có ai quan tâm cảnh báo; alert-service chết thì cảnh báo nằm chờ trong queue bền |
| alert → subscription, alert → user | HTTP | Cần câu trả lời ngay để quyết định gửi cho ai |
| alert → email | Sự kiện | Gửi mail chậm (SMTP vài trăm mili-giây đến vài giây) và có thể lỗi; đẩy vào hàng đợi bền để alert-service không phải chờ và không mất yêu cầu |
| email → gateway | Sự kiện | Thông báo một chiều |

---

## 4. Cooldown

### Vấn đề
Một sự kiện lớn (ví dụ sàn bị hack) sinh ra hàng chục bài báo trong vài phút, nhiều bài đều có |điểm| ≥ 0,8. Không có cooldown, người dùng nhận hàng chục email giống nhau.

### Giải pháp
Sau khi gửi cảnh báo về coin X cho người A, tạo khoá Redis có TTL. Trong thời gian khoá còn sống, mọi cảnh báo khác về X cho A bị bỏ qua. Cooldown tính theo **cặp người – coin**: người A vẫn nhận cảnh báo về coin Y.

### Giá trị cấu hình
Môi trường dev đặt cooldown 5 giây để dễ demo. Ở thực tế nên đặt vài phút đến vài giờ.

### Điểm cần cải thiện
- Kiểm tra và đặt khoá là hai bước rời nên không nguyên tử (file 10, mục 2.3). Dùng một lệnh "đặt nếu chưa có, kèm TTL" sẽ loại bỏ race condition.
- Nếu Redis không kết nối được, hàm cooldown coi như "không có cooldown" — nghĩa là **vẫn gửi**. Đây là lựa chọn "fail open": ưu tiên không bỏ lỡ cảnh báo hơn là tránh gửi trùng.

---

## 5. Email Service và mẫu Strategy

Email-service dùng **mẫu Strategy**: một interface "gửi email" với hai cách cài đặt:

| Chiến lược | Khi nào | Làm gì |
|---|---|---|
| **Console** | Mặc định ở dev (`EMAIL_STRATEGY=console`) | In nội dung email ra log, coi như thành công |
| **SMTP (Gmail)** | `EMAIL_STRATEGY=smtp` | Gửi qua SMTP với STARTTLS, dùng App Password của Gmail |

Chiến lược được chọn một lần lúc khởi động dựa trên cấu hình; có thể đổi lúc chạy.

**Vì sao dùng Strategy?**
- Ở dev, không ai muốn gửi email thật mỗi lần thử — chiến lược console cho phép chạy toàn bộ luồng cảnh báo mà không cần tài khoản email.
- Thêm nhà cung cấp mới (SendGrid, Amazon SES) chỉ cần thêm một lớp chiến lược, không sửa phần consumer.

### Bài học bảo mật
Trước đây Gmail App Password từng được **ghi cứng làm giá trị mặc định trong code** và commit lên repo. Đã gỡ khỏi code, nhưng **xoá khỏi code không xoá khỏi lịch sử Git** — mật khẩu đó vẫn đọc được trong các commit cũ và phải được thu hồi trên tài khoản Google. Giờ mọi thông tin SMTP chỉ đọc từ biến môi trường.

---

## 6. Hiển thị trên giao diện
- **Context cảnh báo** (AlertNotificationContext) mở một kết nối tới namespace `/alerts` dùng chung cho toàn ứng dụng.
- **Chuông thông báo** trên header hiển thị các cảnh báo mới và trạng thái gửi email.
- Trang **`/alerts`** liệt kê cảnh báo; trang **`/subscriptions`** quản lý danh sách coin đang theo dõi; **nút theo dõi** đặt ngay trên biểu đồ.

---

## 7. Lưu ý cấu hình khi chạy bằng Docker
Alert-service gọi user-service để lấy email, với địa chỉ đọc từ biến `USER_SERVICE_URL` (mặc định `http://localhost:3010`). Trong các file Compose hiện tại, biến này **chỉ được khai báo cho api-gateway**, không khai báo cho symbol-alert-service. Bên trong container, `localhost` là chính container đó, nên việc lấy email sẽ thất bại và email không được gửi (thông báo realtime vẫn hoạt động). Khi triển khai cần bổ sung `USER_SERVICE_URL: http://user-service:3010` cho symbol-alert-service.

---

## 8. Tóm tắt thiết kế

| Quyết định | Lý do |
|---|---|
| Tách subscription / alert / email | Mỗi phần thay đổi vì lý do riêng; email dùng lại được |
| Queue bền cho alert và email | Không mất cảnh báo/yêu cầu gửi mail khi service tạm chết |
| Cooldown bằng Redis TTL theo cặp người–coin | Chống spam, tự hết hạn, dùng chung được nếu chạy nhiều bản alert-service |
| Strategy cho email | Dev không cần SMTP; dễ thêm nhà cung cấp |
| Thông báo realtime song song với email | Người online thấy ngay; người offline nhận email |
