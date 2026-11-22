# 10 — Dữ liệu và lưu trữ

Dự án dùng ba kho dữ liệu, mỗi kho cho một loại nhu cầu khác nhau. Đây là cách tiếp cận "polyglot persistence": **chọn kho phù hợp với hình dạng dữ liệu**, thay vì ép mọi thứ vào một cơ sở dữ liệu.

| Kho | Bản chất dữ liệu | Ví dụ |
|---|---|---|
| **MongoDB** | Dữ liệu chính, cần lưu lâu, có cấu trúc linh hoạt | Người dùng, tin tức, kết quả sentiment |
| **Redis** | Dữ liệu ngắn hạn, tự hết hạn, cần đọc ghi cực nhanh | Cooldown cảnh báo |
| **Qdrant** | Vector biểu diễn ý nghĩa, cần tìm theo độ tương đồng | Embedding tin tức |

Còn một loại "dữ liệu" nữa **không nằm trong kho nào**: giá. Giá realtime chảy qua RabbitMQ và nằm trong bộ nhớ của gateway/prediction-service; giá lịch sử luôn được lấy lại từ Binance. Dự án **không lưu giá** vì Binance đã là nguồn lưu trữ đầy đủ và chính xác.

---

## 1. MongoDB

### 1.1. Mỗi service một database
Một máy chủ MongoDB, nhưng các service dùng **database logic riêng**:

| Database | Service sở hữu | Collection |
|---|---|---|
| `tradex` | user-service | `users`, `vip_requests`, `qr_configs` (và `payments` đã định nghĩa nhưng chưa dùng) |
| `tradex_sentiment` | sentiment-service | `collected_news`, `sentiments` |
| `tradex_subscriptions` | symbol-subscription-service | `subscriptions` |
| `tradex_predictions` | prediction-service | (đã cấu hình, hiện chưa ghi dữ liệu) |

chat-agent-service **đọc** `collected_news` (từ `tradex_sentiment`, có dự phòng `tradex`) để nạp vào Qdrant, nhưng không ghi.

**Vì sao mỗi service một database?** Đây là nguyên tắc "database per service" của microservices: service khác không được đọc ghi trực tiếp vào dữ liệu của mình mà phải đi qua API. Lợi ích: đổi cấu trúc dữ liệu trong một service không phá service khác. Dùng chung một máy chủ MongoDB là thoả hiệp hợp lý cho đồ án: tiết kiệm tài nguyên, vẫn giữ được ranh giới logic.

### 1.2. Các collection

**`users`** — xem file 07.

**`vip_requests`**: người yêu cầu (id, username, email), gói, số tiền, trạng thái (`PENDING` / `APPROVED` / `REJECTED`), ghi chú, admin xử lý, thời điểm xử lý. Index theo người dùng, trạng thái, ngày tạo.

**`qr_configs`**: mã ngân hàng, tên ngân hàng, số tài khoản, tên chủ tài khoản, mẫu QR, giá gói tháng, giá gói năm, cờ đang dùng. Chỉ có một cấu hình "đang dùng" tại một thời điểm; cập nhật dạng upsert (có thì sửa, chưa có thì tạo).

**`collected_news`**: tin tức thô do collector của sentiment-service thu. Gồm nguồn (yahoo/reddit), id gốc ở nguồn (dùng để chống trùng), tiêu đề, nội dung, link, thời điểm đăng, thời điểm thu, metadata (ví dụ mã Yahoo `BTC-USD`), cờ đã phân tích chưa và id kết quả sentiment tương ứng.

**`sentiments`**: kết quả phân tích của từng bài: tiêu đề, thời điểm đăng, link, nội dung, symbol, điểm sentiment, cảm xúc, lý giải, **backend đã tạo ra kết quả** (`gemini`, `local:student`, `local:base` hoặc `mock`), thời điểm tạo.
- Index: symbol; thời điểm đăng; thời điểm tạo; và index ghép (symbol, thời điểm đăng giảm dần) cho truy vấn phổ biến nhất "tin mới nhất của BTCUSDT".

**`subscriptions`**: cặp (user_id, symbol) và thời điểm đăng ký. Index **duy nhất** trên cặp (user_id, symbol): một người không thể theo dõi một coin hai lần, kể cả khi hai request tới cùng lúc — chính cơ sở dữ liệu chặn.

### 1.3. Vì sao trường `backend` quan trọng
Trước đây, khi gọi Gemini lỗi, code âm thầm chuyển sang bộ chấm điểm giả (mock) và trả về kết quả trông hoàn toàn bình thường. Hậu quả: khoá API chết mà nhìn dữ liệu không ai biết. Thêm trường `backend` vào **mọi bản ghi** làm cho việc này hiển nhiên và kiểm tra được — chỉ cần đếm số bản ghi theo backend. Đây là bài học về **khả năng quan sát (observability) ở mức dữ liệu**.

### 1.4. Chiến lược index
Nguyên tắc: index theo **truy vấn thực tế**, không index mọi trường.
- Đăng nhập tra theo email → index duy nhất trên email.
- Kiểm tra trùng username khi đăng ký → index duy nhất trên username.
- Admin xem yêu cầu VIP đang chờ → index trên trạng thái.
- Giao diện xem sentiment mới nhất theo coin → index ghép (symbol, thời điểm đăng).

Index ghép đặt symbol trước vì truy vấn luôn lọc theo symbol rồi mới sắp xếp theo thời gian.

### 1.5. Truy vấn tổng hợp
Endpoint "sentiment trung bình của một symbol trong N ngày" dùng **aggregation pipeline** của MongoDB: lọc theo symbol và khoảng thời gian, rồi tính trung bình và đếm số bài — tính ngay trong cơ sở dữ liệu thay vì tải hết về service. Chat agent dùng endpoint này cho công cụ `get_sentiment_summary`.

---

## 2. Redis

### 2.1. Dùng cho việc gì
Hiện tại Redis được dùng **duy nhất cho cooldown cảnh báo** trong symbol-alert-service:
- Khoá có dạng `alert:cooldown:<user_id>:<symbol>`.
- Khi gửi cảnh báo cho một người về một coin, tạo khoá với TTL (mặc định 5 giây trong cấu hình dev — giá trị ngắn để dễ demo; thực tế nên vài phút đến vài giờ).
- Trước khi gửi, kiểm tra khoá còn tồn tại không: còn → bỏ qua; hết → gửi.

**Vì sao đẹp?** "Hết hạn" chính là "hết cooldown". Không cần lưu thời điểm, không cần so sánh giờ, không cần job dọn dẹp.

### 2.2. Cấu hình
- Dev: chạy không mật khẩu, bật AOF (ghi log thao tác xuống đĩa) để dữ liệu sống qua lần khởi động lại.
- Prod: có mật khẩu, không mở cổng ra ngoài.

### 2.3. Chi tiết nâng cao: kiểm tra-rồi-ghi không nguyên tử
Quy trình hiện tại là "kiểm tra tồn tại → gửi → tạo khoá" — ba bước rời. Nếu hai cảnh báo cùng coin tới gần như cùng lúc, cả hai đều thấy "chưa có khoá" và cùng gửi. Cách làm nguyên tử là dùng một lệnh duy nhất "tạo khoá nếu chưa tồn tại, kèm TTL" (SET với NX và EX): ai tạo được khoá thì gửi, ai không tạo được thì bỏ qua.

### 2.4. Những gì Redis *chưa* được dùng
Package `database` có sẵn lớp tiện ích Redis với cache (cache-or-fetch), rate limit, pub/sub. Chúng **chưa được nối vào** service nào. Ứng viên tự nhiên trong tương lai:
- lưu trạng thái đăng ký của WebSocket gateway để gateway thành stateless;
- cache kết quả dự đoán vài chục giây;
- danh sách đen token khi đăng xuất.

---

## 3. Qdrant

### 3.1. Lưu gì
Collection `news_chunks`, **mỗi bài báo một điểm (point)**:
- **Vector**: embedding của tiêu đề + nội dung (cắt tối đa 2.000 ký tự), so sánh bằng **khoảng cách cosine**.
- **Payload**: symbol, tiêu đề, link, thời điểm đăng, nội dung, nguồn, và một "dấu vân tay" nội dung.
- **Index payload** trên symbol và thời điểm đăng — vì công cụ tìm kiếm luôn có thể lọc theo symbol và câu trả lời nhạy cảm với thời gian.

Theo tài liệu của dự án, lần nạp được ghi nhận gồm 227 bài.

### 3.2. Nạp dữ liệu (ingestion)
Một script đọc `collected_news` từ MongoDB, tạo embedding, ghi vào Qdrant. Thiết kế để **chạy lại bao nhiêu lần cũng an toàn (idempotent)**:
- **ID điểm sinh tất định từ link bài** (UUID phiên bản 5 với một namespace cố định). Chạy lại thì cập nhật đúng điểm cũ, không tạo bản trùng.
- **Dấu vân tay nội dung**: bài không đổi thì bỏ qua, không tốn tiền tạo embedding lại.
- Tuỳ chọn tạo lại từ đầu khi đổi mô hình embedding.

### 3.3. Hai loại embedding không trộn lẫn được
- Gemini `gemini-embedding-001`: vector 3.072 chiều.
- Mô hình cục bộ `all-MiniLM-L6-v2`: vector 384 chiều.

Hai loại khác số chiều nên **không thể chung một collection**. Code kiểm tra số chiều khi mở collection: nếu không khớp, báo lỗi ngay thay vì âm thầm ghi vector sai — một lỗi mà nếu không chặn sẽ cho kết quả tìm kiếm vô nghĩa mà không ai biết.

### 3.4. Chế độ nhúng cho test
Qdrant có chế độ chạy ngay trong tiến trình Python, lưu ra một thư mục. Bộ test của chat-agent-service dùng chế độ này cùng một bộ tạo embedding giả — test chạy trên CI mà không cần container Qdrant hay khoá API.

---

## 4. Tóm tắt lựa chọn

| Quyết định | Lý do | Cái giá |
|---|---|---|
| MongoDB cho dữ liệu chính | Schema linh hoạt, dữ liệu dạng JSON, driver tốt cả TS và Python | Không có transaction đa collection đơn giản; không ràng buộc khoá ngoại |
| Mỗi service một database logic | Ranh giới rõ, đổi schema không phá service khác | Muốn dữ liệu của service khác phải gọi API |
| Không lưu giá | Binance đã lưu; tránh đồng bộ | Phụ thuộc Binance khi cần lịch sử |
| Redis cho cooldown | TTL gốc, nhanh, dùng chung giữa nhiều bản sao | Thêm một thành phần |
| Qdrant cho tìm theo nghĩa | Lọc payload + vector, chạy local, có chế độ nhúng | Phải nạp lại khi đổi mô hình embedding |
| Trường `backend` trên mỗi bản ghi | Phát hiện fallback âm thầm | Thêm một trường |
