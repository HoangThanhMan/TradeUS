# 09 — RabbitMQ chuyên sâu

File 03 giải thích *vì sao* dùng message broker. File này đi vào *cách* dự án dùng RabbitMQ: các exchange, queue, routing key, và đặc biệt là **vì sao mỗi queue được cấu hình khác nhau**.

---

## 1. Ôn lại mô hình AMQP

- **Producer** gửi thông điệp tới một **exchange**, kèm **routing key**.
- Exchange dựa vào các **binding** để quyết định sao chép thông điệp vào những **queue** nào.
- **Consumer** đọc thông điệp từ queue.

Một thông điệp có thể vào **nhiều queue** (mỗi queue nhận một bản sao) — đây là fan-out. Nhiều consumer đọc **cùng một queue** thì mỗi thông điệp chỉ tới **một** consumer — đây là chia việc (competing consumers).

### Topic exchange và ký tự đại diện
Mọi exchange trong dự án là loại **topic**. Routing key là các từ nối bằng dấu chấm, binding dùng hai ký tự đại diện:
- `*` khớp đúng một từ;
- `#` khớp không hoặc nhiều từ.

Ví dụ: binding `price.#` khớp `price.btcusdt`, `price.historical.btcusdt`. Binding `sentiment.alert.#` khớp `sentiment.alert.BTCUSDT.extreme_negative`.

**Vì sao chọn topic thay vì fanout hay direct?** Fanout gửi mọi thứ cho mọi queue (không chọn lọc được). Direct đòi khớp chính xác (không có ký tự đại diện). Topic cho phép mỗi consumer chọn đúng nhóm sự kiện mình cần, và thêm loại sự kiện mới chỉ cần đặt routing key mới.

---

## 2. Bản đồ exchange

| Exchange | Ai publish | Routing key | Ai consume |
|---|---|---|---|
| `tradex.prices` | collector-price | `price.<symbol>` | 2 ws-gateway, prediction-service |
| `sentiment.exchange` | sentiment-service | `sentiment.result.<SYMBOL>`, `sentiment.alert.<SYMBOL>.<loại>`, `sentiment.batch.complete` | 2 ws-gateway (cả ba loại), symbol-alert-service (chỉ alert) |
| `alert.exchange` | symbol-alert-service, email-service | `alert.notification.<symbol>`, `alert.email.status` | 2 ws-gateway |
| `email.exchange` | symbol-alert-service | `email.send.alert` | email-service |
| `prediction.exchange` | prediction-service | `prediction.<symbol>.<interval>`, `prediction.alert.<symbol>` | (chưa có consumer) |
| `news.exchange` | (dự phòng) | — | sentiment-service (nghe tin gửi từ bên ngoài) |

Ghi chú:
- prediction-service chỉ publish dự đoán khi bật chế độ tự dự đoán (`auto_predict`, mặc định tắt), nên `prediction.exchange` thường không có lưu lượng.
- sentiment-service có consumer cho `news.exchange` (nhận tin từ nguồn ngoài để phân tích) và một exchange giá tên `price.exchange` — đây là tên khác với exchange giá thật `tradex.prices`, nên consumer đó không nhận được gì từ collector. Đây là phần dự phòng/di sản.

---

## 3. Bản đồ queue và lý do cấu hình

Đây là phần thú vị nhất: **không có cấu hình "đúng" chung cho mọi queue** — mỗi queue được chọn theo bản chất dữ liệu của nó.

| Queue | Bền (durable) | Tự xoá (auto-delete) | Ack | TTL | Lý do |
|---|---|---|---|---|---|
| `ws-gateway.<instance>` (giá) | Không | Có | Tự động (noAck) | — | Giá cũ vô giá trị. Gateway tắt thì không ai cần giữ giá cho nó. Bỏ ack để tối đa tốc độ. |
| `ws-gateway.sentiment.<instance>` | Không | Có | Tự động | — | Client kết nối lại sẽ được gửi 20 kết quả gần nhất qua HTTP, nên không cần giữ thông điệp lỡ. |
| `ws-gateway.alert.<instance>` | Không | Có | Tự động | — | Thông báo realtime chỉ có ý nghĩa với người đang online; email mới là kênh bền. |
| `prediction.price.queue` | Có | Không | Có | 60 giây | Prediction-service cần bộ đệm giá; khởi động lại vẫn nhận được giá của phút gần nhất, nhưng giá cũ hơn 1 phút bị bỏ để không làm lệch bộ đệm. |
| `prediction.historical.queue` | Có | Không | Có | 5 phút | Dành cho nến lịch sử khởi tạo bộ đệm (hiện collector không publish loại này). |
| `symbol-alert.sentiment.queue` | Có | Không | Có | — | Cảnh báo không được mất: alert-service chết thì cảnh báo nằm chờ trong queue. |
| `email.send.queue` | Có | Không | Có | — | Yêu cầu gửi email không được mất. |

### 3.1. Durable / non-durable
- **Durable**: queue tồn tại qua lần khởi động lại broker. Kết hợp với thông điệp persistent, thông điệp được ghi xuống đĩa.
- **Non-durable + auto-delete**: queue biến mất khi consumer cuối cùng ngắt kết nối.

Hệ quả quan trọng: README mô tả "RabbitMQ giữ thông điệp khi consumer không sẵn sàng". Điều này **đúng với queue cảnh báo và email**, nhưng **không đúng với queue giá của gateway** — khi gateway tắt, queue của nó bị xoá và giá trong thời gian đó bị bỏ. Đây là lựa chọn có chủ đích: với giá realtime, **dữ liệu mới quan trọng hơn dữ liệu đầy đủ**.

### 3.2. Vì sao queue của gateway có tên theo instance
Nếu hai gateway dùng chung một queue, RabbitMQ chia thông điệp luân phiên cho hai consumer — mỗi cập nhật giá chỉ tới một gateway, một nửa người dùng không thấy. Đặt tên queue theo instance (`ws-gateway.ws-gateway-1`, `ws-gateway.ws-gateway-2`) tạo ra hai queue riêng, mỗi queue nhận một bản sao. Đây là cách biến chia việc thành fan-out.

Ngược lại, nếu sau này chạy **hai bản email-service**, chúng **nên** dùng chung `email.send.queue` để chia việc — mỗi email chỉ gửi một lần.

### 3.3. Ack, nack và prefetch
- **Ack thủ công**: consumer báo "đã xử lý xong" sau khi xử lý. Nếu consumer chết giữa chừng, thông điệp chưa ack được giao lại. Dùng cho cảnh báo và email.
- **noAck (tự ack)**: broker coi thông điệp đã xong ngay khi gửi đi. Nhanh nhất, nhưng consumer chết là mất. Dùng cho giá.
- **Nack không requeue**: trong `amqp-client`, nếu xử lý lỗi, thông điệp bị từ chối và **không đưa lại vào queue**. Lý do: một thông điệp hỏng (JSON sai) nếu được đưa lại sẽ bị xử lý lỗi mãi mãi ("poison message"). Cấu hình đúng hơn là kèm một dead-letter queue để giữ lại thông điệp lỗi cho việc điều tra — hiện chưa cấu hình.
- **Prefetch**: số thông điệp tối đa broker giao cho consumer mà chưa được ack. Gateway đặt 100 để nhận nhanh theo lô; mặc định của `amqp-client` là 10.

### 3.4. TTL của thông điệp
Queue giá của prediction-service đặt TTL 60 giây: thông điệp nằm quá 60 giây bị bỏ. Nếu prediction-service dừng 10 phút rồi chạy lại, nó không phải xử lý một núi giá cũ — chỉ nhận giá gần đây.

---

## 4. Kết nối lại

### Phía TypeScript (`amqp-client`)
- Bắt sự kiện lỗi/đóng kết nối, đặt trạng thái "đang kết nối lại", thử lại theo chu kỳ cấu hình (gateway: tối đa 10 lần, mỗi lần cách 5 giây).
- Sau khi kết nối lại thành công, **tự đăng ký lại mọi subscription** đã có (queue, binding, handler). Không có bước này, consumer kết nối lại được nhưng không nhận gì.

### Phía Python (aio-pika)
- Mỗi service có một lớp kết nối dạng singleton; consumer chạy trong task nền; nếu task lỗi, nó chờ 5 giây rồi tự khởi động lại.

### Thứ tự khởi động
Compose đặt điều kiện các service phụ thuộc RabbitMQ chỉ khởi động sau khi RabbitMQ báo khoẻ (healthcheck `rabbitmq-diagnostics ping`). Kết hợp với cơ chế kết nối lại, hệ thống vừa khởi động đúng thứ tự, vừa chịu được việc RabbitMQ khởi động lại giữa chừng.

---

## 5. Theo dõi RabbitMQ
Giao diện quản lý tại cổng 15672 (chỉ mở ở môi trường dev) cho xem:
- danh sách exchange, queue, binding;
- số thông điệp tồn đọng mỗi queue — chỉ số quan trọng nhất: tồn đọng tăng dần nghĩa là consumer không theo kịp;
- tốc độ publish/deliver.

Khi đo tải 1.000 client, đây là nơi xác nhận backlog bằng 0.

---

## 6. Tóm tắt nguyên tắc thiết kế
1. **Dữ liệu càng "tươi" càng quan trọng → queue không bền, không ack** (giá).
2. **Dữ liệu không được mất → queue bền, ack thủ công** (cảnh báo, email).
3. **Nhiều bên cần cùng dữ liệu → mỗi bên một queue** (fan-out).
4. **Nhiều worker chia một việc → chung một queue** (competing consumers).
5. **Dữ liệu chỉ có giá trị trong thời gian ngắn → đặt TTL** (giá cho prediction).
6. **Thông điệp hỏng không được lặp vô hạn → nack không requeue** (và lý tưởng là dead-letter queue).
