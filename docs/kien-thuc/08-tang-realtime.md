# 08 — Tầng realtime: từ Binance đến trình duyệt

Đây là phần "xương sống" của hệ thống và là phần duy nhất có **số liệu hiệu năng đo thật**. File này đi theo đường đi của một cập nhật giá, từ sàn Binance tới biểu đồ trên màn hình.

---

## 1. Đường đi tổng quát

Binance (WebSocket) → `collector-price` → RabbitMQ (exchange `tradex.prices`) → `ws-gateway-1` và `ws-gateway-2` (mỗi gateway một queue riêng) → Socket.IO room → Nginx → trình duyệt → KLineCharts.

---

## 2. Collector-price: nghe Binance

### 2.1. Hai luồng dữ liệu từ Binance
Collector mở **hai kết nối WebSocket** tới Binance Spot (`stream.binance.com:9443`):

| Kết nối | Dữ liệu | Tạo ra gì |
|---|---|---|
| **Kline stream** | Cập nhật nến cho mỗi cặp × 9 khung thời gian (1m, 5m, 15m, 30m, 1h, 2h, 4h, 1d, 1w) | Thông điệp nến kèm khung thời gian, giá mở/cao/thấp/đóng, khối lượng, thời điểm mở nến, cờ "nến đã đóng" |
| **AggTrade stream** | Từng giao dịch (đã gộp) của mỗi cặp | Collector **tự dựng nến 1 giây**: gom các giao dịch trong cùng một giây thành OHLCV |

Với 5 cặp mặc định, kline stream gồm 45 luồng con, được đăng ký bằng một lệnh SUBSCRIBE duy nhất trên một kết nối.

**Vì sao tự dựng nến 1 giây?** Binance không cung cấp kline 1 giây trên luồng WebSocket thông thường. Gom từ dữ liệu giao dịch cho phép biểu đồ "nhảy" theo từng giao dịch thật — đây là lý do giao diện cập nhật mượt từng giây.

Cách dựng nến 1 giây:
- Khi khởi động, lấy giá hiện tại qua REST để khởi tạo nến đầu tiên.
- Mỗi giao dịch mới: nếu vẫn trong giây hiện tại → cập nhật cao/thấp/đóng và cộng dồn khối lượng; nếu đã sang giây mới → chốt nến cũ và mở nến mới.
- **Mỗi giao dịch** đều phát ra một cập nhật của nến đang hình thành (không chờ hết giây). Điều này giúp biểu đồ phản ứng tức thì nhưng làm số thông điệp tỉ lệ với số giao dịch trên sàn.

### 2.2. Chuẩn hoá thông điệp
Mọi dữ liệu được đưa về một định dạng chung (giống `PriceMessage` trong `shared-types`) có thêm trường `interval`, `isClosed`, `openTime`, `streamType` (`kline` hoặc `aggTrade`), `source = binance`. Đây là **mẫu Adapter**: các consumer không cần biết định dạng gốc của Binance.

### 2.3. Publish lên RabbitMQ
Routing key có dạng `price.<symbol viết thường>`, ví dụ `price.btcusdt`. Exchange `tradex.prices` loại **topic**. Thông điệp được publish dạng persistent (đánh dấu bền), dù queue nhận ở gateway lại không bền (xem file 09).

### 2.4. Độ bền của collector
- Kết nối Binance rớt → tự kết nối lại sau 5 giây, lặp đến khi thành công.
- Kết nối RabbitMQ rớt → package `amqp-client` tự kết nối lại (tối đa số lần cấu hình).
- Nhận tín hiệu tắt (SIGTERM/SIGINT) → đóng gọn mọi kết nối rồi mới thoát.
- Mỗi 60 giây ghi log trạng thái: các kết nối còn mở không, tổng số thông điệp đã xử lý.

### 2.5. Lưu ý về tài liệu cũ
Biến môi trường `BINANCE_WS_URL` trong Compose trỏ tới Binance **Futures** (`fstream`), và một số tài liệu cũ ghi "Binance futures". Thực tế chương trình chính dùng hai client kết nối **Spot**; client Futures (`client.ts`) vẫn còn trong mã nhưng không được khởi chạy. Trong khi đó notebook huấn luyện LSTM lấy dữ liệu từ API Futures — một khác biệt nhỏ giữa dữ liệu huấn luyện và dữ liệu thời gian thực.

---

## 3. WebSocket Gateway

### 3.1. Ba namespace Socket.IO
Mỗi gateway phục vụ ba "kênh logic" độc lập:

| Namespace | Nội dung | Queue RabbitMQ (mỗi instance một cái) | Room |
|---|---|---|---|
| `/prices` | Giá realtime và nến lịch sử | `ws-gateway.<instance>` nghe `price.#` | `<SYMBOL>:<interval>`, `all` |
| `/sentiment` | Kết quả sentiment, cảnh báo sentiment, hoàn tất lô | `ws-gateway.sentiment.<instance>` | `sentiment:<SYMBOL>`, `sentiment:alerts`, `sentiment:batch` |
| `/alerts` | Cảnh báo cho người theo dõi, trạng thái gửi email | `ws-gateway.alert.<instance>` | `alerts:<SYMBOL>`, `alerts:global` |

**Vì sao tách namespace?** Mỗi loại dữ liệu có nhịp và người nhận khác nhau. Trang chỉ cần sentiment thì không phải nhận giá; trang chỉ cần giá thì không phải xử lý cảnh báo. Mỗi namespace có vòng đời kết nối và logic room riêng, code gọn hơn.

### 3.2. Room theo "symbol:interval"
Khi trình duyệt gửi lệnh `subscribe` với danh sách symbol và một interval:
1. Gateway ghi nhận đăng ký của client trong bộ nhớ.
2. Cho client vào room, ví dụ `BTCUSDT:1m`.
3. **Lấy khoảng 500 nến lịch sử** từ Binance REST và gửi riêng cho client đó qua sự kiện `historical`.

Khi một thông điệp giá tới từ RabbitMQ, gateway chỉ gửi vào room khớp symbol và interval của thông điệp, và gửi thêm vào room `all` (dành cho client muốn nhận tất cả).

**Vì sao room theo cả interval?** Người đang xem biểu đồ 1 phút không cần cập nhật của nến 1 ngày. Room chi tiết giúp mỗi client chỉ nhận đúng luồng nó cần — giảm băng thông và công xử lý phía trình duyệt.

**Vì sao gửi lịch sử khi subscribe?** Để biểu đồ có dữ liệu ngay lập tức thay vì trống trơn chờ các nến mới. Lịch sử lấy trực tiếp từ Binance thay vì lưu trong DB riêng — đơn giản, luôn đúng, không phải đồng bộ.

Lệnh khác: `unsubscribe`, `subscribeAll`, `unsubscribeAll`, `ping`. Mỗi khi có client kết nối/ngắt, gateway phát thống kê số client.

### 3.3. Namespace sentiment và alert
- Khi subscribe sentiment cho một symbol, gateway gọi sentiment-service lấy **20 kết quả gần nhất** của symbol đó và gửi qua sự kiện `sentiment:history`, rồi cho client vào các room liên quan.
- Client của namespace alert tự động được cho vào room `alerts:global`. Cảnh báo sentiment được gửi vào room của symbol và room toàn cục (loại trừ người đã nhận ở room symbol để không nhận trùng). Trạng thái gửi email được gửi vào room toàn cục.

### 3.4. Gateway giữ trạng thái trong bộ nhớ
Danh sách đăng ký của từng client và thành viên các room nằm trong RAM của gateway. Đây là lý do cần sticky session ở Nginx (mục 4). Hệ quả:
- Gateway khởi động lại → mọi client của nó mất kết nối; Socket.IO phía client tự kết nối lại, và frontend gửi lại lệnh subscribe.
- Không thể chuyển một client đang kết nối từ gateway này sang gateway kia.

---

## 4. Nginx: cửa vào và cân bằng tải

### 4.1. Định tuyến
Nginx chọn location theo **tiền tố dài nhất khớp được**:

| Đường dẫn | Đi tới | Ghi chú |
|---|---|---|
| `/health` | Nginx tự trả lời | Cho healthcheck |
| `/api/chatbot` | `web:3000` | Route của Next.js; tiền tố dài hơn nên thắng `/api`; timeout đọc 120 giây vì agent chậm |
| `/api` | `api-gateway:3001` | REST; timeout 60 giây |
| `/socket.io/` | upstream `ws_gateway` | WebSocket; có rate limit; timeout 1 giờ; tắt buffering |
| `/` | `web:3000` | Mọi thứ còn lại: giao diện Next.js |

### 4.2. Vì sao dùng `ip_hash`
Vì gateway giữ trạng thái trong bộ nhớ, **cùng một client phải luôn quay về cùng một gateway** — nếu không, các request sau của Socket.IO (đặc biệt khi dùng long-polling) rơi sang gateway không biết client đó. `ip_hash` băm địa chỉ IP nguồn để chọn gateway, đạt được sticky session mà **không cần kho phiên dùng chung**.

**Cái giá**:
- Chia theo IP, không theo tải: nhiều người sau cùng một NAT (cùng mạng công ty, cùng nhà mạng) dồn vào một gateway. Khi đo tải từ một máy, 100% kết nối vào `ws-gateway-2` — đúng như thiết kế, nhưng cho thấy rõ hạn chế.
- Một gateway chết → client của nó phải kết nối lại (Nginx đánh dấu server lỗi sau 3 lần thất bại, tạm bỏ qua 30 giây).

**Giải pháp chuẩn chưa làm**: biến gateway thành **stateless** — đưa trạng thái đăng ký vào Redis và dùng Socket.IO Redis adapter để các gateway chia sẻ room. Khi đó dùng được mọi chiến lược cân bằng tải và gateway chết không làm mất đăng ký.

### 4.3. Cấu hình WebSocket đúng cách
- Dùng HTTP/1.1 và chuyển tiếp header `Upgrade`/`Connection` (một `map` tự chọn `upgrade` hay `close` tuỳ request có muốn nâng cấp lên WebSocket không).
- Tắt buffering để thông điệp đi ngay.
- Timeout 3600 giây để kết nối lâu dài không bị cắt.
- Giữ 32 kết nối keep-alive tới upstream.

### 4.4. Rate limit
- `limit_req`: mỗi IP 10 request/giây, cho phép dồn 20.
- `limit_conn`: mỗi IP tối đa 50 kết nối đồng thời.

Giới hạn này **có tác dụng thật**: một lần thử tải sớm mở 50 kết nối cùng lúc từ một máy và đều bị từ chối, phải tăng dần tốc độ mở (8 kết nối/giây) mới qua.

### 4.5. Resolve địa chỉ lúc nhận request
Nginx bình thường phân giải tên các server trong khối `upstream` **lúc khởi động**; nếu một tên không tồn tại, Nginx **không chịu chạy**. Trước đây, chỉ vì container `web` không có trong môi trường dev, toàn bộ Nginx sập — kéo theo cả đường WebSocket.

Cách sửa: với `api-gateway` và `web`, đặt địa chỉ vào một **biến** và khai báo DNS nội bộ của Docker (`127.0.0.11`). Nginx khi đó phân giải lúc có request: service nào thiếu thì chỉ route của nó trả 502, các route khác vẫn chạy.

**Bài học**: thành phần dùng chung (như proxy) không được biến lỗi của một service thành lỗi toàn hệ thống.

---

## 5. Phía trình duyệt
- Hook kết nối Socket.IO dùng WebSocket trước, fallback long-polling; tự kết nối lại 5 lần, mỗi lần cách 1 giây.
- Gateway gửi sự kiện `connected` kèm id client và tên instance — giao diện có thể hiển thị đang nối vào gateway nào.
- Hook dữ liệu biểu đồ: nhận `historical` để dựng biểu đồ ban đầu; nhận `price` để cập nhật. Nếu thời điểm mở nến của cập nhật không mới hơn nến cuối → cập nhật nến cuối (nến đang hình thành); nếu mới hơn → thêm nến mới.

Chi tiết frontend ở file 15.

---

## 6. Số liệu hiệu năng đo được

### Điều kiện đo
- Một laptop 7 GB RAM, không GPU, **mọi container trên cùng một máy**.
- Tải tạo bằng một script Node dùng `socket.io-client`; mỗi client đăng ký cả 5 symbol ở khung 1 phút.

### Kết quả

| Kịch bản | Số client | Thông lượng | p50 | p95 | p99 | Lỗi |
|---|---|---|---|---|---|---|
| Qua Nginx (tăng dần 8 client/giây) | 50 | 52,8 msg/s | 2 ms | 4 ms | 5 ms | 0 |
| Thẳng vào 2 gateway | 400 (200/gateway) | 466 msg/s | 3 ms | 6 ms | 8 ms | 0 |
| Thẳng vào 2 gateway | **1.000 (500/gateway)** | **1.154 msg/s** | **5 ms** | **10 ms** | **13 ms** | **0** |

Tại mức 1.000 client, broker có 6 queue, 8 consumer, **tồn đọng (backlog) bằng 0** — consumer theo kịp producer. Phía broker: nhận vào khoảng 118 msg/s, phát ra khoảng 235 msg/s (do fan-out sang 2 gateway).

### Hiểu đúng các con số
- **Độ trễ đo từ lúc gateway gửi đến lúc client nhận**, không phải từ Binance. Muốn đo đầu–cuối cần collector chuyển tiếp thời điểm sự kiện gốc của Binance; hiện chưa làm.
- **1.000 client là mức đã thử, không phải giới hạn**. Giới hạn thật chưa biết.
- Chỉ 5 symbol; thêm symbol thì thông lượng tăng, cần đo lại.
- Chưa thử kịch bản hàng nghìn client cùng kết nối lại một lúc (reconnection storm).
- Một máy duy nhất — không phải cụm phân tán.

---

## 7. Điểm yếu đã biết của tầng realtime

| Vấn đề | Hệ quả | Hướng sửa |
|---|---|---|
| Gateway giữ trạng thái trong RAM | Cần `ip_hash`; restart mất đăng ký | Redis + Socket.IO Redis adapter |
| `ip_hash` chia theo IP | Người dùng sau NAT dồn một gateway | Gateway stateless rồi dùng least-connections |
| Health của collector chỉ đo "kết nối còn mở" | Từng có lúc collector ngừng publish (ở mốc 52.366 thông điệp) nhưng vẫn báo đang kết nối | Health đo **tiến triển**: thời gian từ thông điệp cuối |
| Không chuyển tiếp event time của Binance | Không đo được độ trễ đầu–cuối | Thêm trường thời điểm gốc vào thông điệp |
| CORS của Socket.IO đặt `*` trong code gateway | Mọi trang web đều kết nối được | Đọc danh sách origin từ cấu hình như REST |
