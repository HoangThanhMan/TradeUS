# 05 — Monorepo và thư viện dùng chung

## 1. Cấu trúc thư mục

Toàn bộ dự án nằm trong một repository với bốn thư mục chính:

| Thư mục | Chứa gì |
|---|---|
| `apps/` | Ứng dụng "đối mặt" với người dùng: `web` (Next.js), `api-gateway`, `ws-gateway` |
| `services/` | Các service backend: `user-service`, `collector-price` (TypeScript) và 6 service Python |
| `packages/` | Thư viện TypeScript dùng chung: `amqp-client`, `auth-shared`, `database`, `shared-types` |
| `infra/` | Cấu hình hạ tầng: Nginx |

Ngoài ra:
- `notebook/` — notebook huấn luyện LSTM và file dữ liệu sentiment lịch sử dùng để train.
- `docs/` — tài liệu.
- `assets/` — hình ảnh (sơ đồ kiến trúc).
- `docker-compose.dev.yml`, `docker-compose.prod.yml` — khai báo toàn bộ stack.
- `.github/workflows/ci.yml` — cấu hình CI.

## 2. Vì sao chọn monorepo

| Vấn đề nếu tách nhiều repo | Monorepo giải quyết thế nào |
|---|---|
| Kiểu dữ liệu dùng chung (vai trò user, định dạng thông điệp giá) phải copy sang nhiều repo, dễ lệch nhau | Một package `shared-types`, mọi nơi import cùng một định nghĩa |
| Đổi định dạng thông điệp phải sửa và phát hành nhiều repo theo đúng thứ tự | Sửa producer và consumer trong **cùng một commit** |
| Mỗi repo có quy trình build/test riêng | Một lệnh ở thư mục gốc chạy cho tất cả |
| Nhóm sinh viên ba người khó quản lý quyền và đồng bộ nhiều repo | Một nơi duy nhất để clone, review, mở PR |

**Đánh đổi**: repo lớn hơn; cài dependency lần đầu lâu hơn; CI cần cấu hình để không chạy lại mọi thứ khi chỉ đổi một chỗ.

## 3. npm workspaces

File `package.json` ở gốc khai báo ba vùng làm việc: `apps/*`, `services/*`, `packages/*`. npm sẽ:
- cài toàn bộ dependency một lần ở gốc;
- tạo liên kết để một package có thể import package khác bằng tên, ví dụ `@tradex/auth-shared`, như thể nó được cài từ npm.

Các service Python **không** nằm trong hệ thống npm (chúng có `requirements.txt` và `pyproject.toml` riêng). Chúng ở chung repo nhưng được build và test độc lập.

## 4. Turborepo

Turborepo là công cụ điều phối tác vụ trong monorepo. Các tác vụ được khai báo:

| Tác vụ | Ý nghĩa cấu hình |
|---|---|
| `build` | Phụ thuộc `^build` — build các package phụ thuộc trước. Kết quả (`dist/`, `.next/`) được cache. |
| `dev` | Không cache, chạy lâu dài (server dev). |
| `lint` | Lint các phụ thuộc trước. |
| `test` | Cần build phụ thuộc trước; kết quả coverage được cache. |

**Vì sao cần**: `api-gateway` phụ thuộc `auth-shared`, `auth-shared` phụ thuộc `shared-types`. Không có Turborepo thì phải tự nhớ build theo đúng thứ tự. Turborepo tự suy ra thứ tự từ dependency và **bỏ qua** những gì không đổi nhờ cache.

Các lệnh ở gốc: `dev`, `build`, `lint`, `test`, `clean`, `format` (Prettier).

## 5. Cấu hình TypeScript dùng chung

File `tsconfig.base.json` ở gốc đặt các quy tắc chung: chế độ `strict`, cấm biến không dùng, bật decorator (bắt buộc cho NestJS), và **ánh xạ đường dẫn** để `@tradex/...` trỏ thẳng vào mã nguồn của package khi phát triển. Mỗi app/service kế thừa cấu hình này.

---

## 6. Bốn package dùng chung

### 6.1. `@tradex/shared-types` — "hợp đồng" dữ liệu

Chứa định nghĩa kiểu và DTO dùng chung giữa backend và frontend:
- **Enum vai trò**: `user`, `vip`, `admin`.
- **Trạng thái VIP**: `NONE`, `PENDING` (đã gửi yêu cầu, chờ duyệt), `ACTIVE`, `EXPIRED`.
- **Gói VIP**: `MONTHLY`, `YEARLY`.
- **Payload JWT**: userId, email, role.
- **DTO** (đối tượng nhận dữ liệu) kèm luật kiểm tra: đăng ký (email hợp lệ, mật khẩu 8–128 ký tự, username 3–30 ký tự chỉ gồm chữ, số, gạch dưới, gạch ngang), đăng nhập, cập nhật hồ sơ, đổi mật khẩu, cấu hình QR.
- **Định dạng thông điệp giá** (PriceMessage, dữ liệu nến lịch sử) và **thông điệp sentiment** (kết quả, cảnh báo, hoàn tất lô).

**Vì sao quan trọng**: nếu frontend nghĩ role admin là `"ADMIN"` còn backend dùng `"admin"`, trang admin sẽ không bao giờ hiện. Một nguồn định nghĩa duy nhất loại bỏ loại lỗi này.

### 6.2. `@tradex/auth-shared` — xác thực dùng chung

Gói các thành phần xác thực để API Gateway và User Service dùng giống hệt nhau:
- **Dịch vụ JWT**: tạo cặp access/refresh token, kiểm tra token.
- **Dịch vụ mật khẩu**: băm và so sánh bằng bcrypt; kiểm tra độ mạnh mật khẩu (tối thiểu 8 ký tự, có chữ hoa, chữ thường, số, ký tự đặc biệt).
- **Chiến lược JWT** (Passport): đọc token từ header `Authorization: Bearer ...`, kiểm tra chữ ký và hạn, đảm bảo payload có userId và email.
- **Guard**: `JwtAuthGuard` (yêu cầu đăng nhập, trừ route có `@Public()`), `RolesGuard` (kiểm tra role theo `@Roles(...)`), `LocalAuthGuard`.
- **Decorator**: `@Public()`, `@Roles()`, `@CurrentUser()`.
- **Module động** `forRoot(...)`: service nào dùng chỉ cần truyền khoá bí mật và thời hạn token.

**Vì sao tách thành package**: nếu mỗi service tự viết logic kiểm tra token, sớm muộn sẽ có service kiểm tra lỏng hơn service khác. Dùng chung đảm bảo mọi nơi áp cùng một luật.

### 6.3. `@tradex/database` — truy cập dữ liệu

- **Kết nối MongoDB** dạng module NestJS (đồng bộ hoặc bất đồng bộ đọc từ cấu hình), có thử lại khi kết nối thất bại.
- **Schema Mongoose**: users, vip_requests, qr_configs, payments.
- **Repository trừu tượng** (`AbstractRepository`): các thao tác CRUD chung — tạo, tìm một, tìm theo id (kiểm tra id hợp lệ trước), cập nhật, xoá, đếm, kiểm tra tồn tại. Repository cụ thể (ví dụ của user) chỉ cần kế thừa và thêm truy vấn riêng.
- **Redis**: lớp kết nối dạng Singleton và lớp tiện ích (get/set có TTL, JSON, hash, rate limit, cooldown, cache-or-fetch, pub/sub).

Ghi chú hiện trạng: có hai định nghĩa schema cùng trỏ vào collection `qr_configs` với tên trường khác nhau (một bản dùng `monthlyPrice/yearlyPrice`, bản kia `monthlyAmount/yearlyAmount`). Code đang chạy (admin service) dùng bản `monthlyPrice/yearlyPrice`. Schema `payments` và repository tương ứng có sẵn nhưng chưa được nối vào luồng VIP. Đây là nợ kỹ thuật nên dọn.

### 6.4. `@tradex/amqp-client` — RabbitMQ dùng chung

Ba lớp:
- **AmqpConnection**: quản lý vòng đời kết nối, khai báo exchange (bền vững), tự kết nối lại khi rớt (số lần và khoảng cách cấu hình được), che mật khẩu trong log.
- **AmqpPublisher**: publish thông điệp JSON (mặc định đánh dấu persistent), publish theo lô, publish dữ liệu thô.
- **AmqpConsumer**: khai báo queue, bind theo nhiều mẫu routing key, đặt prefetch, tự ack khi xử lý thành công, **nack không requeue** khi lỗi (tránh một thông điệp hỏng bị xử lý lại vô hạn), và **khôi phục toàn bộ subscription sau khi kết nối lại**.

Logger được truyền vào qua một interface đơn giản, nên collector (dùng pino) và gateway (dùng logger của NestJS) đều cắm vào được.

**Vì sao tách thành package**: collector (publisher) và WebSocket gateway (consumer) đều cần logic kết nối lại — đây là phần dễ sai nhất khi làm với RabbitMQ. Viết một lần, dùng hai nơi.

Các service Python không dùng package này (khác ngôn ngữ); mỗi service Python có module `rabbitmq/connection.py` riêng theo cùng một khuôn mẫu dựa trên aio-pika.

---

## 7. Sơ đồ phụ thuộc

- `web` → `shared-types`
- `api-gateway` → `auth-shared`, `shared-types`
- `user-service` → `auth-shared`, `database`, `shared-types`
- `ws-gateway` → `amqp-client`, `shared-types`
- `collector-price` → `amqp-client`, `shared-types`
- `auth-shared` → `shared-types`
- `database` → `shared-types`

`shared-types` không phụ thuộc gì nên luôn được build đầu tiên.
