# 20 — Từ điển thuật ngữ

Giải nghĩa ngắn các thuật ngữ xuất hiện trong bộ tài liệu, sắp theo bảng chữ cái. Cột "Xem thêm" chỉ file giải thích kỹ hơn.

| Thuật ngữ | Nghĩa | Xem thêm |
|---|---|---|
| **Access token** | JWT sống ngắn (15 phút) gửi kèm mỗi request để chứng minh đã đăng nhập | 06 |
| **Ack / Nack** | Consumer báo broker đã xử lý xong (ack) hoặc từ chối (nack) một thông điệp | 09 |
| **Adapter** | Pattern chuyển định dạng/giao diện của bên ngoài sang dạng hệ thống dùng | 18 |
| **aggTrade** | Luồng giao dịch đã gộp của Binance; dùng để dựng nến 1 giây | 08 |
| **Aggregation pipeline** | Cơ chế tính toán (lọc, nhóm, trung bình) ngay trong MongoDB | 10 |
| **API Gateway** | Service đứng trước, là cửa vào duy nhất cho request REST | 07 |
| **AOF** | Chế độ Redis ghi log mọi thao tác xuống đĩa để không mất dữ liệu khi khởi động lại | 10 |
| **App Router** | Cách định tuyến của Next.js: mỗi thư mục trong `app/` là một trang | 15 |
| **Auto-delete queue** | Queue tự xoá khi consumer cuối cùng ngắt kết nối | 09 |
| **Backpressure** | Áp lực ngược: bên nhận chậm làm hàng đợi dài ra thay vì chặn bên gửi | 03 |
| **Backtest** | Chạy thử chiến lược giao dịch trên dữ liệu quá khứ | 15 |
| **Baseline** | Cách dự đoán ngây thơ làm mốc; mô hình phải tốt hơn mới có giá trị | 12 |
| **bcrypt** | Thuật toán băm mật khẩu chậm có chủ đích, có salt | 06 |
| **Binding** | Luật nối queue với exchange theo mẫu routing key | 09 |
| **Bollinger Bands** | Dải trên/dưới cách trung bình 2 độ lệch chuẩn; độ rộng phản ánh biến động | 02, 12 |
| **Bucket accuracy** | Độ chính xác khi gom điểm sentiment về ba nhóm tăng/trung tính/giảm | 11 |
| **Build args** | Tham số truyền vào lúc build image Docker | 16 |
| **Caddy** | Web server tự động lấy và gia hạn chứng chỉ HTTPS | 16 |
| **Checkpoint** | File lưu trọng số mô hình kèm cấu hình và tham số cần để nạp lại | 12 |
| **Cold start** | Lúc mới khởi động, chưa đủ dữ liệu để dự đoán | 12 |
| **Competing consumers** | Nhiều consumer đọc chung một queue để chia việc | 09 |
| **Cooldown** | Khoảng thời gian không gửi lại cảnh báo cùng loại cho cùng người | 14 |
| **CORS** | Cơ chế trình duyệt cho phép/chặn gọi API khác tên miền | 02 |
| **Cosine distance** | Độ đo khoảng cách giữa hai vector theo góc; dùng trong Qdrant | 10 |
| **CrossEntropy** | Hàm mất mát cho bài toán phân loại | 11 |
| **Database per service** | Mỗi service sở hữu dữ liệu riêng, không đọc ghi trực tiếp dữ liệu service khác | 10 |
| **Dead-letter queue (DLQ)** | Queue chứa thông điệp bị từ chối để điều tra sau | 09 |
| **Defense in depth** | Phòng thủ nhiều lớp: kiểm tra bảo mật ở nhiều nơi | 06 |
| **Dependency Injection** | Đối tượng nhận phụ thuộc từ bên ngoài thay vì tự tạo | 18 |
| **Directional accuracy** | Tỉ lệ dự đoán đúng hướng tăng/giảm | 12 |
| **Distillation** | Huấn luyện mô hình nhỏ bắt chước nhãn của mô hình lớn | 11 |
| **Docker Compose** | Công cụ khai báo và chạy nhiều container bằng một file | 16 |
| **DTO** | Đối tượng mô tả dữ liệu đầu vào kèm luật kiểm tra | 05 |
| **Durable queue** | Queue tồn tại qua lần khởi động lại broker | 09 |
| **Embedding** | Vector số biểu diễn ý nghĩa một đoạn văn | 13 |
| **EMV / VietQR** | Chuẩn mã QR thanh toán; VietQR là chuẩn liên ngân hàng Việt Nam | 07 |
| **Event-driven** | Kiến trúc trong đó service phản ứng với sự kiện thay vì gọi nhau trực tiếp | 03 |
| **Exchange** | Thành phần RabbitMQ nhận thông điệp và định tuyến vào queue | 09 |
| **Fallback** | Phương án dự phòng khi thành phần chính lỗi | 18 |
| **Fan-out** | Một thông điệp được sao chép tới nhiều queue | 03, 09 |
| **Fine-tuning** | Huấn luyện tiếp một mô hình có sẵn trên dữ liệu riêng | 11 |
| **Function calling / Tool calling** | LLM yêu cầu gọi một công cụ với tham số cụ thể trước khi trả lời | 13 |
| **Guard** | Thành phần NestJS quyết định request có được vào route không | 06 |
| **Healthcheck** | Endpoint/lệnh kiểm tra service còn hoạt động | 16 |
| **Hermetic test** | Test không phụ thuộc mạng, DB hay dịch vụ ngoài | 17 |
| **Idempotent** | Chạy lại nhiều lần cho cùng kết quả, không tạo bản trùng | 10 |
| **Index (MongoDB)** | Cấu trúc giúp tìm nhanh theo trường | 10 |
| **`ip_hash`** | Chiến lược cân bằng tải của Nginx: chọn server theo IP client | 08 |
| **JWT** | Token đã ký chứa thông tin người dùng, tự kiểm tra được | 06 |
| **Kline** | Tên Binance gọi cho nến (candlestick) | 08 |
| **KLineCharts** | Thư viện vẽ biểu đồ tài chính dùng ở frontend | 15 |
| **Liveness / Readiness** | "Tiến trình còn sống không" / "đã sẵn sàng nhận việc chưa" | 16 |
| **LLM** | Mô hình ngôn ngữ lớn (ở đây là Gemini) | 13 |
| **Load balancer** | Thành phần chia request cho nhiều bản sao service | 08 |
| **Log return** | Logarit của tỉ số giá đóng nến này / nến trước | 12 |
| **LoRA** | Kỹ thuật fine-tune chỉ huấn luyện thêm một lượng nhỏ tham số | 11 |
| **LSTM** | Mạng nơ-ron hồi quy có cổng nhớ, xử lý chuỗi thời gian | 12 |
| **MACD** | Chỉ báo hiệu hai EMA nhanh/chậm | 02, 12 |
| **Majority class** | Baseline luôn đoán lớp phổ biến nhất | 12 |
| **Mean pooling** | Lấy trung bình vector các token để ra vector câu | 11 |
| **Message broker** | Trung gian truyền thông điệp giữa các service (RabbitMQ) | 02 |
| **Microservices** | Kiến trúc chia hệ thống thành nhiều service nhỏ độc lập | 03 |
| **Mock** | Bộ thay thế giả; ở đây là bộ chấm sentiment theo từ khoá | 11 |
| **Monorepo** | Nhiều dự án chung một repository | 05 |
| **MSE** | Sai số bình phương trung bình; hàm mất mát cho hồi quy | 12 |
| **Multi-stage build** | Dockerfile nhiều giai đoạn: build riêng, image chạy gọn | 16 |
| **Namespace (Socket.IO)** | Kênh logic trên cùng một server Socket.IO | 08 |
| **noAck** | Chế độ broker coi thông điệp đã xong ngay khi gửi | 09 |
| **OHLCV** | Open, High, Low, Close, Volume — năm số mô tả một nến | 02 |
| **Payload (Qdrant)** | Dữ liệu đi kèm vector (tiêu đề, link, symbol…) | 10 |
| **Peer dependency** | Dependency mà package yêu cầu ứng dụng cung cấp, tránh cài trùng | 16 |
| **Persistence (baseline)** | Đoán thay đổi kế tiếp bằng thay đổi vừa xảy ra | 12 |
| **Persistent message** | Thông điệp được đánh dấu để ghi xuống đĩa nếu queue bền | 09 |
| **Prefetch** | Số thông điệp tối đa chưa ack broker giao cho một consumer | 09 |
| **Prompt caching** | Cơ chế nhà cung cấp LLM tái sử dụng phần prompt lặp lại để giảm chi phí | 11 |
| **Pub/Sub** | Mô hình publish/subscribe: bên phát không biết bên nhận | 02, 18 |
| **p50 / p95 / p99** | Phân vị độ trễ: 50%, 95%, 99% thông điệp nhanh hơn mức này | 08 |
| **Qdrant** | Vector database mã nguồn mở | 10 |
| **Queue** | Hàng đợi chứa thông điệp chờ xử lý | 09 |
| **RAG** | Tìm tài liệu liên quan rồi đưa vào prompt cho LLM | 13 |
| **Rate limit** | Giới hạn số request mỗi client trong một khoảng thời gian | 08 |
| **Recall** | Trong số mẫu thật thuộc một lớp, tỉ lệ mô hình bắt được | 11 |
| **Refresh token** | Token sống dài dùng để xin access token mới | 06 |
| **Repository** | Lớp đóng gói truy cập dữ liệu | 18 |
| **Resolver (Nginx)** | Cấu hình DNS để Nginx phân giải tên lúc có request | 08 |
| **Reverse proxy** | Server đứng trước nhận request từ ngoài và chuyển vào trong | 02 |
| **RMSE / MAE** | Căn sai số bình phương trung bình / sai số tuyệt đối trung bình | 12 |
| **RobustScaler** | Chuẩn hoá dùng trung vị và khoảng tứ phân vị, chịu được outlier | 12 |
| **Role** | Vai trò người dùng: user, vip, admin | 06 |
| **Room (Socket.IO)** | Nhóm client để gửi tin cho cả nhóm | 08 |
| **Routing key** | Nhãn trên thông điệp để exchange định tuyến | 09 |
| **RSI** | Chỉ số sức mạnh tương đối, 0–100 | 02, 12 |
| **Salt** | Chuỗi ngẫu nhiên trộn vào trước khi băm mật khẩu | 06 |
| **Sentiment** | Điểm cảm xúc của tin tức, từ −1 đến +1 | 11 |
| **sessionStorage** | Kho lưu trữ của trình duyệt, mất khi đóng tab | 15 |
| **Singleton** | Pattern chỉ có một thể hiện của lớp | 18 |
| **Sliding window** | Cửa sổ N bước gần nhất làm đầu vào mô hình | 12 |
| **SSE** | Server-Sent Events: server đẩy dữ liệu một chiều qua HTTP | 02, 13 |
| **Stateless** | Không giữ trạng thái giữa các request trong bộ nhớ service | 06, 08 |
| **Sticky session** | Một client luôn được đưa về cùng một bản sao service | 08 |
| **Strategy** | Pattern chọn thuật toán thay thế được lúc chạy | 18 |
| **Symbol** | Cặp giao dịch, ví dụ BTCUSDT | 02 |
| **System prompt** | Hướng dẫn nền cho LLM, quy định vai trò và cách trả lời | 13 |
| **Template Method** | Pattern lớp cha định khung, lớp con cài bước riêng | 18 |
| **Topic exchange** | Exchange định tuyến theo mẫu routing key có ký tự đại diện | 09 |
| **Trace** | Bản ghi các bước một lượt agent đã làm | 13 |
| **Train/serve skew** | Đặc trưng khác nhau giữa lúc huấn luyện và lúc phục vụ | 12 |
| **TTL** | Thời gian sống; hết hạn thì dữ liệu tự bị xoá/bỏ | 09, 10 |
| **Turborepo** | Công cụ điều phối build/test trong monorepo, có cache | 05 |
| **Upsert** | Có thì cập nhật, chưa có thì tạo mới | 10 |
| **Vector database** | Cơ sở dữ liệu tìm kiếm theo độ gần của vector | 10 |
| **WebSocket** | Kết nối hai chiều lâu dài giữa client và server | 02 |
| **Workspace (npm)** | Cơ chế npm quản lý nhiều package trong một repo | 05 |
