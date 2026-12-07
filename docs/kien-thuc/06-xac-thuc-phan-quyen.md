# 06 — Xác thực và phân quyền

## 1. Tổng quan

TradeUS dùng **JWT không trạng thái (stateless)**: sau khi đăng nhập, server cấp cho trình duyệt một token đã ký. Mỗi request sau đó gửi kèm token; server chỉ cần kiểm tra chữ ký là biết người dùng là ai, không phải tra cơ sở dữ liệu phiên đăng nhập.

Các thành phần tham gia:
- **Frontend**: lưu token, gắn token vào header mỗi request.
- **API Gateway**: nơi đăng nhập/đăng ký, cấp token, kiểm tra token ở cửa cho mọi route.
- **User Service**: lưu người dùng, kiểm tra lại token trên các endpoint cần bảo vệ của chính nó.
- **Package `auth-shared`**: logic JWT, mật khẩu, guard, decorator dùng chung (file 05).

---

## 2. Đăng ký

1. Người dùng nhập email, username, mật khẩu trên trang `/auth`.
2. Frontend gửi tới `POST /api/v1/auth/register`.
3. API Gateway kiểm tra dữ liệu theo DTO (email hợp lệ, mật khẩu 8–128 ký tự, username 3–30 ký tự hợp lệ). Trường lạ bị từ chối (`forbidNonWhitelisted`).
4. Gateway **băm mật khẩu bằng bcrypt** rồi gửi sang user-service.
5. User-service kiểm tra email và username chưa tồn tại (trả 409 nếu trùng), lưu người dùng với vai trò mặc định `user`, trạng thái VIP `NONE`.
   - User-service cũng có khả năng tự băm mật khẩu. Để không băm hai lần, nó kiểm tra: nếu chuỗi mật khẩu đã có dạng của một hash bcrypt (bắt đầu bằng `$2`) thì giữ nguyên.
6. Gateway tạo cặp token và trả về cho frontend cùng thông tin người dùng (không có mật khẩu).

**Vì sao băm ở gateway?** Mật khẩu gốc chỉ tồn tại trong bộ nhớ của gateway trong thời gian ngắn nhất, không đi tiếp qua mạng nội bộ dưới dạng rõ.

---

## 3. Đăng nhập

1. Frontend gửi email + mật khẩu tới `POST /api/v1/auth/login`.
2. Gateway gọi endpoint **nội bộ** của user-service để lấy người dùng theo email — endpoint này trả về cả **mật khẩu đã băm**.
3. Gateway so sánh mật khẩu nhập vào với hash bằng bcrypt.
4. Đúng → tạo cặp token; sai hoặc không có user → trả 401 "Invalid email or password" (không tiết lộ là sai email hay sai mật khẩu).

**Vì sao so sánh ở gateway thay vì user-service?** Gateway là nơi duy nhất cấp token; giữ toàn bộ quy trình đăng nhập ở một chỗ giúp dễ kiểm soát. Cái giá là endpoint nội bộ trả hash mật khẩu phải được bảo vệ ở tầng mạng (xem mục 7).

---

## 4. Access token và refresh token

| | Access token | Refresh token |
|---|---|---|
| Thời hạn | 15 phút | 7 ngày |
| Nội dung | userId, email, role | chỉ userId |
| Dùng để | Gửi kèm mọi request cần đăng nhập | Xin cặp token mới khi access token hết hạn |
| Nơi gửi | Header `Authorization: Bearer ...` | Body của `POST /api/v1/auth/refresh` |

### Vì sao cần hai loại token
- Access token sống ngắn: nếu bị lộ, kẻ xấu chỉ dùng được tối đa 15 phút.
- Refresh token sống dài: người dùng không phải đăng nhập lại mỗi 15 phút.
- Khi refresh, gateway **lấy lại thông tin mới nhất của người dùng** từ user-service rồi mới tạo token. Nhờ vậy, nếu vai trò thay đổi (ví dụ vừa được duyệt VIP), token mới sẽ mang vai trò mới.

### Một chi tiết an toàn
Cả hai loại token được ký bằng **cùng một khoá bí mật**. Điều gì ngăn một người dùng refresh token như access token? Chiến lược JWT yêu cầu payload phải có **cả userId và email**; refresh token chỉ có userId nên bị từ chối khi dùng làm access token. Tuy vậy, dùng hai khoá riêng vẫn là cách làm chắc chắn hơn (file 19).

### Hệ quả cần biết: vai trò "cũ" trong token
Vai trò nằm trong access token. Khi admin duyệt VIP, token hiện tại của người dùng **vẫn ghi vai trò `user`** cho tới khi được làm mới (refresh hoặc đăng nhập lại). Đây là đặc tính chung của JWT stateless: đổi lấy việc không phải tra DB mỗi request.

### Đăng xuất
Endpoint logout chỉ trả về thông báo thành công; việc đăng xuất thực chất là **frontend xoá token**. Token đã cấp vẫn hợp lệ đến khi hết hạn vì hệ thống không có danh sách đen (blacklist). Với access token 15 phút, rủi ro này được giới hạn.

---

## 5. Phân quyền theo vai trò

### 5.1. Mặc định là "phải đăng nhập"
Trong API Gateway, `JwtAuthGuard` và `RolesGuard` được đăng ký là **guard toàn cục**: mọi route đều yêu cầu token hợp lệ, trừ route được đánh dấu `@Public()`.

Các route public: trang chào, `/health`, đăng nhập, đăng ký, refresh, health của prediction-service.

**Vì sao "mặc định đóng"?** Nếu mặc định mở và phải nhớ gắn guard cho từng route, chỉ cần quên một route là lộ dữ liệu. Mặc định đóng thì quên `@Public()` chỉ khiến một route công khai bị chặn — lỗi an toàn và dễ phát hiện.

### 5.2. Kiểm tra vai trò
Route gắn `@Roles(ADMIN)` chỉ cho người có role `admin` vào. `RolesGuard` đọc danh sách role yêu cầu từ metadata của route và so với role trong token. Nếu route không gắn `@Roles`, mọi người đã đăng nhập đều vào được.

| Nhóm route | Yêu cầu |
|---|---|
| `/auth/login`, `/auth/register`, `/auth/refresh` | Public |
| `/users/profile`, `/users/profile/password` | Đăng nhập (thao tác trên chính mình) |
| `/users`, `/users/:id` (xem, sửa, xoá người khác) | Admin |
| `/admin/qr-config`, `/admin/vip-requests/...` | Admin |
| `/vip/request`, `/vip/config` | Đăng nhập |
| `/predictions/...`, `/sentiments/...`, `/collect/...`, `/subscriptions/...` | Đăng nhập |

### 5.3. "Chính mình" được bảo đảm thế nào
Với hồ sơ cá nhân, gateway **không lấy id từ URL** mà lấy userId từ token (qua `@CurrentUser()`), rồi tự ghép vào đường dẫn gửi sang user-service. Người dùng không thể sửa hồ sơ người khác bằng cách đổi id trên URL.

---

## 6. Phòng thủ nhiều lớp ở User Service

User-service cũng nạp `auth-shared` với **cùng khoá bí mật** và gắn guard cho các endpoint nhạy cảm (danh sách người dùng, xoá, đổi vai trò, kích hoạt VIP chỉ cho admin; xem/sửa/đổi mật khẩu cần đăng nhập). API Gateway chuyển tiếp nguyên header Authorization, nên user-service tự kiểm tra lại được.

**Vì sao kiểm tra hai lần?** Nếu một ngày ai đó gọi thẳng user-service (bỏ qua gateway), các thao tác quản trị vẫn bị chặn. Đây là nguyên tắc **defense in depth** (phòng thủ theo chiều sâu).

Đổi mật khẩu yêu cầu nhập đúng mật khẩu cũ và mật khẩu mới phải đạt độ mạnh (chữ hoa, chữ thường, số, ký tự đặc biệt, tối thiểu 8 ký tự).

---

## 7. Mô hình tin cậy và rủi ro

Một số endpoint của user-service **không có guard** vì được thiết kế cho service khác gọi:
- tra người dùng theo id (nội bộ) — symbol-alert-service dùng để lấy email người theo dõi;
- tra người dùng theo email **kèm hash mật khẩu** — gateway dùng khi đăng nhập;
- kiểm tra email/username đã tồn tại.

| Môi trường | Mức rủi ro |
|---|---|
| Dev (`docker-compose.dev.yml`) | Mọi cổng được mở ra máy host — gọi được trực tiếp. Chỉ chấp nhận được trên máy cá nhân. |
| Prod (`docker-compose.prod.yml`) | Chỉ Nginx và web mở ra ngoài; user-service chỉ nằm trong mạng nội bộ Docker. |

Rủi ro còn lại: bất cứ thứ gì chạy được trong mạng nội bộ (ví dụ một container bị chiếm quyền) đều gọi được các endpoint này. Hướng khắc phục: xác thực giữa các service (khoá dùng chung, mTLS) hoặc network policy chỉ cho phép đúng service gọi đúng endpoint.

Các điểm khác cần biết:
- Các route proxy của subscription nhận `user_id` **từ body/query do client gửi**, không lấy từ token. Một người dùng đã đăng nhập về lý thuyết có thể đăng ký/huỷ theo dõi thay người khác. Nên sửa bằng cách gateway lấy userId từ token như cách làm với hồ sơ.
- Route chat `/api/chatbot` đi thẳng vào Next.js rồi sang chat-agent-service, **không qua API Gateway**, nên hiện không yêu cầu đăng nhập.
- WebSocket gateway không kiểm tra token: ai kết nối cũng nhận được giá và sentiment. Đây là dữ liệu công khai nên chấp nhận được, nhưng cảnh báo cũng được phát cho room toàn cục.

---

## 8. Phía frontend

- Token được lưu trong **sessionStorage**: đóng tab là mất phiên. Đơn giản và giảm thời gian token tồn tại trên máy so với localStorage, nhưng vẫn đọc được bởi JavaScript trên trang (nên chống XSS là quan trọng). Phương án an toàn hơn là cookie `HttpOnly`, đổi lại phải xử lý CSRF.
- `AuthContext` của React giữ thông tin người dùng hiện tại, tự gọi `/users/profile` khi tải trang để khôi phục phiên.
- Nhận mã 401 khi lấy hồ sơ → xoá token và chuyển về `/auth`.
- Các service gọi prediction/sentiment có logic thử refresh token khi gặp lỗi xác thực rồi gọi lại.

---

## 9. Tóm tắt các lựa chọn

| Lựa chọn | Lý do | Cái giá |
|---|---|---|
| JWT stateless | Không cần lưu phiên; service nào có khoá cũng tự kiểm tra | Không thu hồi token tức thì; vai trò trong token có thể cũ |
| Access 15 phút + refresh 7 ngày | Cân bằng an toàn và tiện lợi | Phải xử lý luồng refresh |
| bcrypt 10 vòng | Chuẩn công nghiệp, chống dò mật khẩu | Mỗi lần đăng nhập tốn vài chục mili-giây CPU |
| Guard toàn cục, mặc định đóng | Quên khai báo không gây lộ dữ liệu | Phải nhớ `@Public()` cho route công khai |
| Kiểm tra token ở cả gateway và user-service | Phòng thủ nhiều lớp | Hai nơi phải dùng cùng khoá |
| Endpoint nội bộ không xác thực | Đơn giản cho giao tiếp service–service | Phụ thuộc hoàn toàn vào cách ly mạng |
