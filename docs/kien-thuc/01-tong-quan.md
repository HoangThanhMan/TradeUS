# 01 — Tổng quan dự án

## 1. TradeUS là gì?

TradeUS là một **nền tảng phân tích thị trường tiền mã hoá (crypto) theo thời gian thực**. Người dùng mở trình duyệt và thấy:

- biểu đồ giá của các cặp giao dịch như BTC/USDT, ETH/USDT cập nhật liên tục từng giây;
- điểm cảm xúc (sentiment) của tin tức mới nhất về từng đồng coin;
- dự đoán hướng giá của nến tiếp theo do một mô hình học sâu (LSTM) đưa ra;
- một trợ lý chat trả lời câu hỏi về thị trường dựa trên dữ liệu thật của hệ thống;
- công cụ backtest để thử một chiến lược giao dịch trên dữ liệu quá khứ;
- cảnh báo khi có tin tức gây biến động mạnh với đồng coin mình theo dõi.

Dự án là **đồ án tốt nghiệp của nhóm 3 sinh viên** Khoa Công nghệ Thông tin — Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM. Trong repo, dự án mang nhiều tên: `USTrading` (README), `TradeUS` (tên repo), `tradex` (tên monorepo và tiền tố của các package nội bộ). Ba tên này là cùng một hệ thống.

## 2. Bài toán dự án giải quyết

Người giao dịch crypto thường phải mở nhiều công cụ cùng lúc: một sàn để xem biểu đồ, một trang tin tức, một nhóm chat để đoán tâm lý thị trường, một công cụ khác để thử chiến lược. TradeUS gom các nguồn thông tin đó vào **một giao diện duy nhất** và bổ sung lớp phân tích AI:

| Nhu cầu của người dùng | Tính năng tương ứng |
|---|---|
| Xem giá đang thay đổi thế nào | Biểu đồ nến realtime, nhiều khung thời gian, nhiều cặp cùng lúc |
| Biết tin tức đang tốt hay xấu | Sentiment tin tức: điểm từ −1 đến +1 và nhãn cảm xúc |
| Muốn một "ý kiến thứ hai" về hướng giá | Dự đoán LSTM kèm tín hiệu BUY / SELL / HOLD |
| Hỏi nhanh "thị trường đang thế nào?" | Chat agent trả lời dựa trên dự đoán, sentiment và tin tức thật |
| Thử chiến lược trước khi dùng tiền thật | Backtest với chiến lược mẫu hoặc tự xây |
| Không muốn bỏ lỡ tin quan trọng | Đăng ký theo dõi coin, nhận cảnh báo qua giao diện và email |

## 3. Đối tượng người dùng và vai trò

Hệ thống có ba vai trò (role):

| Vai trò | Quyền |
|---|---|
| **user** (người dùng thường) | Đăng ký, đăng nhập, xem biểu đồ, dùng các tính năng phân tích, đăng ký theo dõi coin, gửi yêu cầu nâng cấp VIP |
| **vip** (thành viên VIP) | Như user, kèm thông tin gói VIP (tháng/năm) và ngày hết hạn |
| **admin** (quản trị viên) | Duyệt hoặc từ chối yêu cầu VIP, cấu hình tài khoản ngân hàng nhận tiền, quản lý người dùng |

Quy trình VIP: người dùng chọn gói, quét mã QR chuyển khoản ngân hàng (chuẩn VietQR), gửi yêu cầu; admin kiểm tra tiền đã về và bấm duyệt. Việc xác nhận thanh toán là **thủ công** — hệ thống không kết nối trực tiếp với ngân hàng.

## 4. Danh sách tính năng chi tiết

### 4.1. Biểu đồ và phân tích kỹ thuật
- **Single chart**: một biểu đồ nến lớn, cập nhật theo từng giao dịch, hỗ trợ dạng nến, đường, cột, vùng.
- **Multi chart**: theo dõi 2–4 cặp giao dịch trên cùng một màn hình với bố cục 1×1, 1×2, 2×1, 2×2.
- **Multi timeframe**: cùng một cặp nhưng hiển thị nhiều khung thời gian cạnh nhau (1 giây, 1 phút, 1 giờ, 1 ngày).
- **Chỉ báo kỹ thuật**: MA, EMA, SMA, BOLL, SAR, BBI, RSI, MACD, VOL…
- **Công cụ vẽ**: đường xu hướng, Fibonacci retracement, các hình hình học, vẽ tự do.

### 4.2. Thành phần AI
- **Sentiment tin tức**: tin từ Yahoo Finance (và Reddit nếu được cấu hình) được tự động thu thập mỗi 5 phút, chấm điểm sentiment, gán một trong sáu cảm xúc (Optimism, Greed, Excitement, Fear, Anger, Pessimism) và xác định đồng coin bị ảnh hưởng.
- **Dự đoán giá**: mô hình LSTM dự đoán log return của nến kế tiếp, quy đổi ra giá dự đoán và tín hiệu STRONG_BUY / BUY / HOLD / SELL / STRONG_SELL.
- **Chat agent**: trợ lý dùng LLM Gemini, tự quyết định gọi các "công cụ" (lấy dự đoán, lấy sentiment, tìm tin tức) rồi viết câu trả lời có dẫn chứng.

### 4.3. Backtest
- Lấy dữ liệu nến lịch sử từ Binance.
- Chiến lược mẫu: Moving Average Crossover, Bollinger Bands Bounce, RSI quá mua/quá bán, MACD Cross, Volume Breakout.
- Tự xây chiến lược nhiều điều kiện (SMA, EMA, giá, RSI, MACD, Bollinger, Keltner, mẫu nến).
- Kết quả: lịch sử lệnh, tỉ lệ thắng, lãi/lỗ, sụt giảm vốn tối đa, đánh dấu điểm mua/bán trên biểu đồ.
- Toàn bộ backtest chạy **trên trình duyệt**, không có backend riêng (xem file 15).

### 4.4. Người dùng, VIP và cảnh báo
- Đăng ký, đăng nhập bằng email và mật khẩu; phiên đăng nhập dùng JWT.
- Đổi mật khẩu, cập nhật hồ sơ.
- Nâng cấp VIP qua VietQR, admin duyệt.
- Đăng ký theo dõi coin; khi có tin sentiment cực mạnh (|điểm| ≥ 0,8), người theo dõi nhận thông báo realtime và email.

## 5. Phạm vi và những điều dự án **không** khẳng định

Đây là phần quan trọng để hiểu đúng dự án:

- **Không đặt lệnh giao dịch thật.** Hệ thống chỉ đọc dữ liệu thị trường công khai của Binance, không kết nối tài khoản sàn, không xử lý tiền của người dùng.
- **Chưa từng phục vụ người dùng thật.** Hệ thống đã chạy đầy đủ trên máy phát triển và có hướng dẫn deploy, nhưng chưa vận hành công khai.
- **Không phải giao dịch tần suất cao.** Độ trễ tính bằng mili-giây đến giây, phù hợp cho hiển thị, không phù hợp cho giao dịch tốc độ cao.
- **Mô hình ML chưa thắng baseline.** Khi đánh giá nghiêm túc, mô hình LSTM đoán đúng hướng giá 49,1% số nến — thấp hơn mức 50,9% của chiến lược "luôn đoán tăng". Mô hình sentiment tự fine-tune cũng kém hơn checkpoint gốc chưa huấn luyện. Dự án ghi nhận trung thực các kết quả âm tính này (chi tiết ở file 11 và 12).
- **Dự đoán và sentiment chỉ mang tính tham khảo**, không phải lời khuyên tài chính.

## 6. Bức tranh kỹ thuật trong một đoạn

Hệ thống gồm **11 service backend** (viết bằng NestJS/TypeScript và FastAPI/Python), một **frontend Next.js**, và các thành phần hạ tầng: **RabbitMQ** (truyền thông điệp), **MongoDB** (dữ liệu chính), **Redis** (cooldown cảnh báo), **Qdrant** (tìm kiếm tin tức theo nghĩa), **Nginx** (điểm vào duy nhất và cân bằng tải). Tất cả được đóng gói bằng **Docker** và chạy bằng **Docker Compose**. Giá từ Binance đi qua RabbitMQ tới hai WebSocket gateway rồi đẩy xuống trình duyệt; các yêu cầu thông thường đi qua API Gateway; chat đi qua một luồng streaming riêng.

Các file tiếp theo đi sâu vào từng phần của bức tranh này.

## 7. Thành viên nhóm

| MSSV | Họ tên |
|---|---|
| 22120192 | Nguyễn Đăng Long |
| 22120200 | Hoàng Thanh Mẫn |
| 22120212 | Trần Đức Minh |

Video demo: https://www.youtube.com/watch?v=X3NT7YbfFSU
