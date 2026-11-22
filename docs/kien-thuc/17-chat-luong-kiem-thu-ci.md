# 17 — Chất lượng: kiểm thử, CI và bài học từ bug

## 1. Chiến lược kiểm thử

### 1.1. Các tầng kiểm thử
| Tầng | Kiểm tra gì | Hiện trạng trong dự án |
|---|---|---|
| **Unit test** | Một hàm/lớp riêng lẻ | Có cho chỉ báo kỹ thuật, backend sentiment cục bộ, agent và nạp dữ liệu |
| **Integration test** | Nhiều thành phần cùng chạy (service + DB + broker) | Có một số test cần MongoDB/RabbitMQ thật, **không chạy trên CI** |
| **End-to-end test** | Toàn hệ thống qua trình duyệt | Chưa có |
| **Đánh giá mô hình** | Chất lượng ML so với baseline | Có harness cho LSTM và sentiment |
| **Load test** | Hiệu năng dưới tải | Đã chạy thủ công cho tầng realtime, chưa đưa vào CI |

### 1.2. Nguyên tắc "hermetic" trên CI
CI **chỉ chạy test kín** (hermetic): không cần MongoDB, RabbitMQ, khoá API hay tải mô hình. Lý do:
- Nhanh và ổn định: không phụ thuộc mạng hay dịch vụ ngoài.
- Không cần bí mật trong môi trường CI.
- Một test lúc qua lúc trượt vì mạng chập chờn còn tệ hơn không có test.

Các suite cần hạ tầng thật được **loại theo đường dẫn** một cách tường minh trong cấu hình CI (không phải âm thầm bỏ qua), để ai đọc cũng thấy cái gì chưa được phủ.

### 1.3. Thiết kế để test được
Nhiều quyết định thiết kế xuất phát từ việc muốn test được:
- Mã tính chỉ báo tách khỏi module dùng PyTorch → test chỉ báo không cần cài torch.
- Backend sentiment cục bộ import torch **lười** → các test cần ML tự bỏ qua khi không có torch.
- Chat agent có planner theo luật đi cùng đường thực thi với Gemini → test toàn bộ đường ống không cần gọi mạng.
- Qdrant chế độ nhúng + bộ embedding giả → test tìm kiếm không cần container.
- Mô tả công cụ của agent là dữ liệu thuần, không phải đối tượng SDK → test được mà không import SDK.

---

## 2. CI với GitHub Actions

### 2.1. Khi nào chạy
Mỗi pull request vào `main` và mỗi lần push lên `main`. Một push mới vào cùng PR **huỷ lần chạy đang dở** thay vì xếp hàng — tiết kiệm thời gian chờ.

### 2.2. Bốn job

| Job | Lint | Test | Ghi chú |
|---|---|---|---|
| **prediction-service** | Ruff trên module chỉ báo, harness đánh giá và file test | pytest: 17 test chỉ báo | Chỉ cài numpy, pydantic |
| **chat-agent-service** | Ruff trên toàn bộ app, scripts, tests | pytest: khoảng 46 hàm test (agent, công cụ, SSE, trace, nạp dữ liệu) | Qdrant nhúng + embedding giả |
| **sentiment-service** | Ruff trên phần ML, eval, training, test backend cục bộ | pytest: 14 test backend cục bộ | Test cần ML tự bỏ qua khi không có torch; test cần MongoDB/RabbitMQ bị loại |
| **user-service** | ESLint (chế độ **chỉ báo cáo**, không chặn) | Jest | Cài từ gốc monorepo |

### 2.3. Vì sao lint chỉ áp cho một phần mã
Mã nguồn cũ có sẵn rất nhiều cảnh báo. Bật lint chặn trên toàn bộ ngay lập tức sẽ làm CI đỏ vĩnh viễn — và một CI luôn đỏ thì không ai nhìn nữa. Cách làm:
- **Python**: lint chặn chỉ trên những file đang được test/mới viết; phần còn lại dọn dẹp ở các thay đổi riêng.
- **user-service**: có khoảng 490 cảnh báo tồn đọng, phần lớn là dữ liệu Mongoose không có kiểu. Lint chạy ở chế độ `continue-on-error`: kết quả vẫn **hiện trong log** nhưng không chặn merge. Khi dọn xong thì bỏ chế độ này.
- Script lint của package có cờ tự sửa (`--fix`); CI phải **báo cáo chứ không sửa**, nên ESLint được gọi trực tiếp không kèm cờ đó.

### 2.4. Phạm vi còn thiếu
- 7 trong 11 service chưa có job CI.
- Không có integration test liên service, E2E, load test trong CI.
- Không có kiểm tra build Docker trong CI.

---

## 3. Harness đánh giá mô hình — một dạng "test" đặc biệt
Hai harness đánh giá (LSTM và sentiment) đóng vai trò như test cho chất lượng ML:
- **Tái lập trước khi đo**: harness LSTM dựng lại đúng tập dữ liệu của notebook và khớp RMSE đã lưu (367,95 USD) trước khi so sánh.
- **Luôn có baseline**: naive, majority class, persistence cho LSTM; majority class và checkpoint chưa huấn luyện cho sentiment.
- **Kiểm tra cách ly tập đánh giá**: đảm bảo không bài nào trong tập đánh giá nằm trong tập train/validation.
- **Kiểm tra lệch huấn luyện – phục vụ**: so từng đặc trưng giữa đường huấn luyện và đường phục vụ — đây là cách phát hiện lỗi `bb_width` lệch 100 lần.
- **Sinh báo cáo** dạng Markdown + JSON để tái lập và so sánh qua thời gian.

---

## 4. Các bug đáng nhớ và bài học

| # | Bug | Nguyên nhân | Cách sửa / Trạng thái | Bài học |
|---|---|---|---|---|
| 1 | Nginx không khởi động nếu một backend chết | Nginx phân giải tên server trong `upstream` lúc đọc cấu hình | Dùng resolver DNS của Docker + biến trong proxy_pass → phân giải lúc request | Thành phần dùng chung không được biến lỗi một service thành lỗi toàn hệ thống |
| 2 | Collector ngừng publish ở mốc 52.366 thông điệp nhưng vẫn báo đang kết nối | Health chỉ xét socket còn mở | **Chưa sửa** | Health phải đo **tiến triển** (thời gian từ thông điệp cuối), không chỉ trạng thái kết nối |
| 3 | Tìm tin mất 25 giây | Tạo embedding đồng bộ trong hàm async, chặn vòng lặp sự kiện | Chuyển sang luồng phụ → 52 ms | Một lời gọi CPU đồng bộ trong code async chặn mọi request khác |
| 4 | Health của chat-agent báo lỗi giả | Health tự tạo client Qdrant thứ hai, đụng khoá thư mục của client đầu | Dùng chung một client mỗi tiến trình | Health check chỉ quan sát, không cấp phát tài nguyên |
| 5 | Khoá Gemini và Gmail App Password bị commit | Ghi cứng làm giá trị mặc định trong config | Gỡ khỏi code, đọc từ biến môi trường; phải thu hồi | Xoá khỏi code không xoá khỏi lịch sử Git |
| 6 | Test mặc định kiểm tra "Hello World!" vẫn nằm đó | Test chưa bao giờ được chạy | CI phát hiện ngay lần đầu, đã sửa | Test không được chạy thì không phải là độ phủ |
| 7 | Fallback sentiment âm thầm | Gemini lỗi thì trả kết quả mock trông như thật | Thêm trường `backend` vào mọi bản ghi, `/health` báo backend thực | Fallback phải nhìn thấy được |
| 8 | `bb_width` lệch 100 lần giữa train và serve | Thư viện trả phần trăm, code tự viết trả tỉ lệ | Phát hiện bằng harness; ghim bằng unit test | Lệch train/serve không gây crash, chỉ cho kết quả sai — phải chủ động kiểm |
| 9 | Healthcheck Nginx luôn "không khoẻ" | wget thử IPv6 trước, Nginx chỉ nghe IPv4 | Dùng `127.0.0.1` | Kiểm tra cả healthcheck chứ không chỉ ứng dụng |
| 10 | api-gateway khởi động lại liên tục trong Docker | Hai bản NestJS trong image (một lồng trong package dùng chung) | Xoá bản lồng trong Dockerfile | Thư viện dùng chung nên khai báo framework là peer dependency |
| 11 | Chatbot trả 404 sau khi qua Nginx | Nginx chuyển `/api/chatbot` sang api-gateway, nhưng route này thuộc Next.js | Thêm location riêng dài hơn `/api` trỏ về web | Hiểu quy tắc chọn location của proxy |
| 12 | Tên model Gemini "biến mất" | Google gỡ các model cũ | Đưa tên model vào biến môi trường | Phụ thuộc bên ngoài thay đổi; cấu hình hoá những gì hay đổi |

---

## 5. Những gì một reviewer nên hỏi tiếp
- Làm sao biết một service đã chết nếu không ai mở log? → cần metrics và alerting.
- Đổi định dạng thông điệp giá thì cái gì báo lỗi? → hiện chỉ có kiểu TypeScript dùng chung; phía Python không được kiểm tra. Cần contract test hoặc schema thông điệp.
- Luồng cảnh báo có test đầu–cuối không? → chưa; lỗi cấu hình `USER_SERVICE_URL` (file 14) là loại lỗi mà integration test sẽ bắt được.
