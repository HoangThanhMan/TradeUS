# 15 — Frontend Next.js

## 1. Tổng quan
Frontend là một ứng dụng **Next.js 16 (App Router) + React 19 + TypeScript**, dùng Tailwind CSS 4 cho giao diện, KLineCharts cho biểu đồ, socket.io-client cho realtime, react-markdown để hiển thị câu trả lời của chat, và three.js để vẽ quả địa cầu trang trí ở trang đăng nhập.

Hầu hết các trang là **client component** (chạy trên trình duyệt) vì chúng giữ kết nối WebSocket và vẽ biểu đồ tương tác. Phần chạy phía server duy nhất đáng kể là route `/api/chatbot`.

---

## 2. Các trang

| Đường dẫn | Chức năng |
|---|---|
| `/` | Chuyển hướng ngay sang `/auth` (phía server) |
| `/auth` | Đăng nhập / đăng ký; có quả địa cầu 3D |
| `/dashboard` | Trang chính: biểu đồ lớn, thanh công cụ vẽ, chỉ báo, các bảng bên phải (sentiment, dự đoán, chat), nút theo dõi |
| `/multi-chart` | 2–4 biểu đồ của nhiều cặp với các bố cục 1×1, 1×2, 2×1, 2×2 |
| `/multi-timeframe` | Một cặp, nhiều khung thời gian cạnh nhau |
| `/backtest` | Cấu hình và chạy backtest, xem kết quả |
| `/alerts` | Danh sách cảnh báo |
| `/subscriptions` | Quản lý coin đang theo dõi |
| `/profile` | Hồ sơ, đổi mật khẩu, thông tin VIP |
| `/vip-register` | Chọn gói VIP, hiện mã QR thanh toán, gửi yêu cầu |
| `/admin` | Duyệt/từ chối yêu cầu VIP, cấu hình tài khoản nhận tiền (chỉ admin; người khác bị chuyển hướng) |

---

## 3. Tổ chức mã nguồn
- `app/` — các trang và route.
- `src/components/` — thành phần giao diện: công cụ biểu đồ (biểu đồ, lớp vẽ, Fibonacci, mức giá, chọn symbol/khung thời gian, nút theo dõi), thanh công cụ, và các bảng (header, menu, chuông thông báo, bảng sentiment, bảng dự đoán, bảng chat).
- `src/hooks/` — logic tái sử dụng: kết nối WebSocket, dữ liệu biểu đồ, cài đặt biểu đồ, quản lý hình vẽ, nhiều biểu đồ, ticker 24 giờ, WebSocket sentiment, WebSocket cảnh báo, form đăng nhập.
- `src/contexts/` — trạng thái toàn cục: người dùng đăng nhập (AuthContext), cảnh báo (AlertNotificationContext).
- `src/services/` — lớp gọi API: auth, user, prediction, sentiment, subscription.
- `src/utils/` — engine backtest, tiện ích biểu đồ.
- `src/types/` — kiểu dữ liệu.

**Vì sao tách hooks / services / components?** Component chỉ lo hiển thị; hook lo trạng thái và vòng đời (mở/đóng kết nối); service lo gọi HTTP. Ví dụ hook kết nối WebSocket được dùng lại ở dashboard, multi-chart, multi-timeframe và backtest.

---

## 4. Biểu đồ realtime

### 4.1. Luồng dữ liệu vào biểu đồ
1. Hook WebSocket kết nối tới namespace `/prices` (địa chỉ từ `NEXT_PUBLIC_PRICE_WS_URL`), lắng nghe sự kiện `connected` để biết đã kết nối và đang ở gateway nào.
2. Khi đã kết nối, trang gửi `subscribe` với symbol và khung thời gian đang chọn.
3. Hook dữ liệu biểu đồ nhận `historical` → dựng toàn bộ danh sách nến ban đầu.
4. Nhận `price` → so thời điểm mở nến của cập nhật với nến cuối:
   - không mới hơn → cập nhật nến cuối (nến đang hình thành);
   - mới hơn → thêm nến mới.
5. Đổi symbol hoặc khung thời gian → huỷ đăng ký cũ, xoá dữ liệu, đăng ký mới.

### 4.2. KLineCharts
Thành phần biểu đồ bọc KLineCharts: các kiểu hiển thị (nến, đường, cột, vùng), quản lý chỉ báo (thêm/bớt MA, EMA, BOLL, SAR, BBI, RSI, MACD, VOL…), thanh thông tin OHLCV.

### 4.3. Công cụ vẽ
Đường xu hướng, mức giá, Fibonacci retracement, hình học, vẽ tự do. Trạng thái hình vẽ được quản lý trong một hook riêng; hình vẽ được xoá khi tải lại trang (chỉ trạng thái "hiện/ẩn hình vẽ" được nhớ trong localStorage).

---

## 5. Các bảng phân tích trên dashboard

| Bảng | Nguồn dữ liệu | Cách cập nhật |
|---|---|---|
| **Sentiment** | Namespace `/sentiment`: lịch sử 20 bài khi subscribe, kết quả mới đẩy realtime; REST cho các truy vấn khác | Realtime |
| **Dự đoán (ML Prediction)** | REST `/predictions/predict` | Tự gọi lại mỗi 30 giây khi ở chế độ live |
| **Chat** | `POST /api/chatbot`, đọc stream SSE, ghép từng mẩu `text`, hiển thị bằng markdown | Streaming |

Bảng sentiment và dự đoán được đánh dấu **"VIP Only"** trên thanh bên. Việc kiểm tra VIP hiện thực hiện **ở phía trình duyệt** (đọc thông tin người dùng trong sessionStorage); API Gateway chỉ yêu cầu đăng nhập cho các endpoint đó, không kiểm tra vai trò VIP. Nghĩa là giới hạn VIP hiện là giới hạn giao diện, chưa phải giới hạn bảo mật — muốn thực thi thật cần gắn kiểm tra vai trò ở gateway.

---

## 6. Xác thực phía client
- Token lưu trong **sessionStorage** (đóng tab là mất phiên).
- **AuthContext** giữ người dùng hiện tại, khôi phục phiên khi tải trang bằng cách gọi `/users/profile`.
- Lỗi 401 khi lấy hồ sơ → xoá token, chuyển về `/auth`.
- Service gọi dự đoán/sentiment thử làm mới token khi gặp lỗi xác thực.
- Các trang cần quyền (admin) tự kiểm tra và chuyển hướng.

Chi tiết và đánh đổi ở file 06.

---

## 7. Biến môi trường của frontend

| Biến | Dùng cho |
|---|---|
| `NEXT_PUBLIC_API_URL` | Gốc REST, **phải kết thúc bằng `/api/v1`** |
| `NEXT_PUBLIC_PRICE_WS_URL` | Namespace `/prices` |
| `NEXT_PUBLIC_SENTIMENT_WS_URL` | Namespace `/sentiment` |
| `NEXT_PUBLIC_ALERT_WS_URL` | Namespace `/alerts` |
| `CHAT_AGENT_SERVICE_URL` | (phía server) địa chỉ chat-agent-service cho route `/api/chatbot` |

Các biến `NEXT_PUBLIC_*` được **nhúng vào bundle lúc build**. Đổi giá trị phải build lại; khởi động lại container không có tác dụng. Không có biến nào tên `NEXT_PUBLIC_WS_URL` — đặt sai tên thì giá, sentiment và cảnh báo "chết im lặng".

---

## 8. Backtest chạy trên trình duyệt

### 8.1. Vì sao không có backend backtest
- Backtest một chiến lược trên vài nghìn nến là phép tính nhẹ, trình duyệt làm được trong chớp mắt.
- Không tốn tài nguyên server, không cần lưu kết quả, mỗi người dùng tự chạy trên máy mình.
- Dữ liệu lịch sử lấy trực tiếp từ Binance REST công khai.

**Cái giá**: không lưu/chia sẻ được kết quả; muốn tính phức tạp hơn (tối ưu tham số qua hàng nghìn tổ hợp) sẽ chậm trên trình duyệt.

### 8.2. Cách engine hoạt động
1. **Lấy dữ liệu**: gọi Binance lấy nến của symbol/khung thời gian trong khoảng ngày chọn.
2. **Tính chỉ báo** cần cho các điều kiện của chiến lược (SMA, EMA, RSI, MACD, Bollinger, Keltner…).
3. **Duyệt từng nến**: kiểm tra điều kiện vào lệnh (ví dụ SMA 10 cắt lên SMA 30).
4. **Quản lý lệnh**: mỗi lệnh có stop-loss và take-profit theo phần trăm (mặc định 3% và 6%); kiểm tra bằng giá cao/thấp của nến xem chạm mức nào.
5. **Tổng hợp**: lịch sử lệnh, tỉ lệ thắng, tổng lãi/lỗ, đường vốn, sụt giảm vốn tối đa.
6. **Vẽ lên biểu đồ**: mũi tên mua/bán/thoát lệnh, lớp chỉ báo.

Có chiến lược mẫu (MA Crossover, Bollinger Bounce, RSI, MACD Cross, Volume Breakout) và trình xây chiến lược nhiều điều kiện. Tham số mặc định đề xuất: BTCUSDT, khung 1 giờ, năm 2024, vốn 10.000.

### 8.3. Những điều cần biết khi đọc kết quả backtest
- **Mỗi lần chỉ lấy tối đa 1.000 nến** trong một request tới Binance. Với khung 1 giờ trong cả năm (~8.760 nến), chỉ khoảng 1.000 nến đầu được dùng. Muốn đủ cần phân trang nhiều request.
- **Nếu gọi Binance lỗi, engine tự sinh dữ liệu giả ngẫu nhiên** để vẫn chạy được. Kết quả khi đó không phản ánh thị trường thật; giao diện nên báo rõ trường hợp này.
- **Tuỳ chọn "AI prediction" trong backtest không dùng mô hình LSTM.** Đó là một hàm chấm điểm theo luật (RSI, SMA 20/50, vị trí so với dải Bollinger, khối lượng) cộng thêm nhiễu ngẫu nhiên, kèm một khoảng chờ giả lập "đang nạp mô hình". Nó chặn lệnh khi điểm cho hướng giảm. Vì có thành phần ngẫu nhiên, chạy lại cùng cấu hình có thể ra kết quả khác. Đây là phần mô phỏng cho demo; để có giá trị thật cần thay bằng lời gọi tới prediction-service với dữ liệu lịch sử, hoặc ghi rõ là bộ lọc heuristic.
- Engine **không tính phí giao dịch và trượt giá**.

---

## 9. Route server-side `/api/chatbot`
Một proxy mỏng sang chat-agent-service (file 13):
- kiểm tra có câu hỏi và symbol;
- chuyển tiếp với timeout 60 giây (cấu hình được);
- **chuyển thẳng stream** về trình duyệt; timeout chỉ huỷ khi stream kết thúc;
- lỗi từ agent → trả 502 kèm thông tin ngắn.

Trước đây route này gọi thẳng Gemini; giờ toàn bộ logic nằm ở chat-agent-service và **định dạng SSE giữ nguyên**, nên bảng chat không phải sửa.

---

## 10. Tóm tắt lựa chọn

| Lựa chọn | Lý do | Cái giá |
|---|---|---|
| Next.js App Router | Định tuyến theo thư mục, có route server cho proxy chat | Biến public đóng băng lúc build |
| KLineCharts | Chuyên cho biểu đồ tài chính, nhiều chỉ báo sẵn | Ít phổ biến hơn TradingView |
| Một hook WebSocket dùng chung | Tái sử dụng ở nhiều trang | — |
| Room theo symbol:interval | Chỉ nhận đúng dữ liệu cần | Đổi khung phải huỷ và đăng ký lại |
| Backtest trên trình duyệt | Không tốn server, nhanh | Giới hạn 1.000 nến/lần, không lưu kết quả |
| Token trong sessionStorage | Đơn giản, phiên ngắn | Dễ bị XSS đọc; so với cookie HttpOnly |
| Kiểm tra VIP ở giao diện | Nhanh để demo | Chưa phải giới hạn bảo mật thật |
