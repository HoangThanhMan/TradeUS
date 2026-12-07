# 07 — API Gateway và User Service

## Phần A — API Gateway

### 1. Vai trò
API Gateway là "cửa chính" của mọi request REST. Nó làm bốn việc:
1. **Xác thực**: kiểm tra JWT (file 06).
2. **Phân quyền**: kiểm tra vai trò.
3. **Kiểm tra dữ liệu đầu vào**: theo DTO dùng chung.
4. **Chuyển tiếp (proxy)** request tới service phía sau và trả kết quả về.

Gateway **không chứa nghiệp vụ** (trừ đăng nhập/đăng ký). Nghiệp vụ nằm ở service phía sau.

### 2. Cấu hình chung
- **Tiền tố toàn cục** `api/v1`: mọi đường dẫn đều bắt đầu bằng `/api/v1`. Có phiên bản trong URL giúp sau này ra `v2` mà không phá client cũ. (Thiếu `/v1` trong biến môi trường của frontend là lỗi rất hay gặp — mọi request trả 404.)
- **ValidationPipe toàn cục**: loại bỏ trường không khai báo, từ chối request có trường lạ, tự chuyển kiểu (chuỗi "10" → số 10).
- **CORS**: danh sách origin đọc từ `CORS_ORIGINS`.
- **Timeout proxy** 30 giây.

### 3. Các nhóm route

| Tiền tố | Đi tới | Chức năng |
|---|---|---|
| `/auth` | (tự xử lý, gọi user-service) | Đăng nhập, đăng ký, refresh, profile, me, logout |
| `/users` | user-service | Hồ sơ của mình, đổi mật khẩu; admin quản lý người dùng |
| `/admin` | user-service | Cấu hình QR, danh sách/duyệt/từ chối yêu cầu VIP |
| `/vip` | user-service | Tạo yêu cầu VIP, lấy cấu hình QR công khai |
| `/predictions` | prediction-service | Dự đoán, trạng thái bộ đệm, thông tin model, danh sách symbol, cập nhật sentiment thủ công |
| `/sentiments` | sentiment-service | Phân tích một/nhiều bài, danh sách gần đây, theo symbol, trung bình theo symbol, tin tiêu cực hôm nay |
| `/collect` | sentiment-service | Kích hoạt thu thập Reddit/Yahoo/tất cả, xem tin chờ phân tích, phân tích tin chờ, thống kê |
| `/subscriptions` | symbol-subscription-service | Đăng ký/huỷ theo dõi, danh sách theo user, người theo dõi theo symbol, kiểm tra |

### 4. Cơ chế proxy
Một `ProxyService` dùng chung cho mọi controller:
- Ghép URL gốc của service (đọc từ biến môi trường như `USER_SERVICE_URL`) với đường dẫn đích.
- **Lọc header**: bỏ `host`, `content-length`, `connection` (các header này thuộc về kết nối hiện tại, chuyển tiếp nguyên sẽ gây lỗi), giữ lại `Authorization` để service phía sau tự kiểm tra lại.
- **Chuyển đổi lỗi**:
  - service phía sau không mở cổng (connection refused) → 503 "Service ... is unavailable";
  - service phía sau trả lỗi → giữ nguyên mã lỗi và thông điệp, thêm tên service.

**Vì sao viết proxy thủ công từng route thay vì "chuyển tiếp mọi thứ"?** Mỗi route được khai báo rõ ràng nên:
- gắn được quyền riêng cho từng route (ví dụ chỉ admin);
- gateway kiểm soát được userId lấy từ token (với route hồ sơ);
- danh sách API công khai nhìn thấy được ngay trong code.

Cái giá: thêm một endpoint ở service phía sau phải thêm một route ở gateway.

### 5. Health
`/api/v1/health` trả trạng thái của gateway. Không kiểm tra service phía sau (để health của gateway không bị kéo theo khi một service khác chết).

---

## Phần B — User Service

### 1. Trách nhiệm
- Lưu và quản lý người dùng.
- Quản lý yêu cầu VIP và trạng thái VIP.
- Quản lý cấu hình tài khoản ngân hàng nhận thanh toán (QR config).

### 2. Mô hình dữ liệu người dùng
Collection `users` gồm: email (chữ thường, duy nhất), mật khẩu đã băm, username (duy nhất), tên hiển thị, vai trò, trạng thái VIP, gói VIP, ngày hết hạn VIP, thời điểm yêu cầu VIP, thời điểm tạo/cập nhật.

Index: email (duy nhất), username (duy nhất), ngày tạo (giảm dần, cho danh sách mới nhất), trạng thái VIP (cho admin lọc).

Khi chuyển thành JSON để trả về: bỏ `_id` thô, thêm `id` dạng chuỗi, **luôn bỏ trường mật khẩu**. Ngoài ra service còn có hàm loại mật khẩu thủ công trước khi trả về — thêm một lớp an toàn.

### 3. Kiến trúc trong service
Theo lớp:
- **Controller**: nhận request, gắn guard.
- **Service**: nghiệp vụ (kiểm tra trùng, băm mật khẩu, tính ngày hết hạn).
- **Repository**: truy vấn MongoDB, kế thừa repository trừu tượng dùng chung.

**Vì sao có lớp repository?** Service không phụ thuộc trực tiếp vào Mongoose. Muốn đổi cách lưu (hoặc giả lập DB khi test) chỉ cần thay repository.

### 4. Các chức năng
- Tạo người dùng (kiểm tra trùng email/username).
- Danh sách có phân trang (admin).
- Xem, cập nhật hồ sơ (kiểm tra trùng khi đổi email/username).
- Xoá (admin).
- Đổi mật khẩu (kiểm tra mật khẩu cũ và độ mạnh mật khẩu mới).
- Đổi vai trò (admin, chỉ chấp nhận giá trị hợp lệ).
- Kích hoạt VIP thủ công theo số ngày (admin).
- Tìm kiếm theo email/username/tên (repository có sẵn).

Script `seed-admin` tạo tài khoản admin ban đầu (cần chạy khi triển khai mới; đổi mật khẩu mặc định ngay sau đó).

---

## Phần C — Quy trình VIP và thanh toán VietQR

### 1. Các bước

| Bước | Ai | Việc gì | Trạng thái |
|---|---|---|---|
| 1 | Admin | Cấu hình ngân hàng, số tài khoản, tên chủ tài khoản, giá gói tháng/năm | — |
| 2 | Người dùng | Vào trang `/vip-register`, chọn gói | `NONE` |
| 3 | Frontend | Hiển thị mã QR VietQR với số tiền và nội dung chuyển khoản điền sẵn | — |
| 4 | Người dùng | Quét bằng app ngân hàng, chuyển tiền, bấm gửi yêu cầu | yêu cầu `PENDING`, user `vipStatus = PENDING` |
| 5 | Admin | Kiểm tra tài khoản đã nhận tiền, bấm duyệt hoặc từ chối | — |
| 6a | Hệ thống (duyệt) | User thành role `vip`, `vipStatus = ACTIVE`, hết hạn sau 1 tháng hoặc 1 năm; yêu cầu `APPROVED`, ghi admin duyệt và thời điểm | `ACTIVE` |
| 6b | Hệ thống (từ chối) | User về `vipStatus = NONE`; yêu cầu `REJECTED` kèm ghi chú | `NONE` |

Luật nghiệp vụ:
- Mỗi người chỉ có **một yêu cầu đang chờ** tại một thời điểm.
- Yêu cầu đã xử lý không thể xử lý lại.
- Số tiền lấy từ cấu hình QR hiện tại; nếu chưa cấu hình thì dùng mặc định (99.000đ/tháng, 990.000đ/năm).

### 2. Mã QR được tạo thế nào
Frontend tạo URL ảnh theo dịch vụ **VietQR Quick Link** (`img.vietqr.io`): mã ngân hàng, số tài khoản, mẫu hiển thị, số tiền và nội dung chuyển khoản (gồm tên người dùng và gói). Ảnh trả về là mã QR theo chuẩn VietQR mà mọi app ngân hàng Việt Nam quét được.

User-service còn có một `QrCodeService` tự dựng chuỗi QR theo chuẩn **EMV/NAPAS** (các trường định dạng, mã BIN ngân hàng, số tài khoản, mã tiền tệ 704 = VND, số tiền, mã quốc gia VN, nội dung, checksum CRC16). Service này hiện **chưa được dùng** trong luồng đang chạy; nó là phương án tự chủ nếu không muốn phụ thuộc dịch vụ ảnh bên ngoài.

### 3. Vì sao chọn cách này
- **Không cần cổng thanh toán**: cổng thanh toán đòi đăng ký doanh nghiệp, hợp đồng và phí. VietQR chuyển khoản trực tiếp vào tài khoản, miễn phí.
- **Người dùng quen thuộc**: mọi app ngân hàng đều quét được.
- **Nội dung chuyển khoản chứa username** giúp admin đối chiếu nhanh.

**Cái giá**: xác nhận thủ công; không có webhook ngân hàng báo tiền đã về; admin có thể duyệt nhầm.

### 4. Hạn chế hiện tại
- **Không có tác vụ tự hết hạn VIP**: repository có hàm tìm VIP đã quá hạn, nhưng chưa có job định kỳ nào gọi nó để hạ vai trò. VIP sẽ còn nguyên sau ngày hết hạn cho tới khi admin xử lý.
- Duyệt VIP gồm hai thao tác riêng (cập nhật user, rồi cập nhật yêu cầu) không nằm trong một transaction; nếu thao tác thứ hai lỗi, dữ liệu có thể lệch.
- Token của người vừa được duyệt vẫn mang vai trò cũ cho tới khi refresh (file 06).
