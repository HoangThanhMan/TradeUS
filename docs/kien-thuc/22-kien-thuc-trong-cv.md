# 22 — Kiến thức đằng sau từng dòng CV

File này lấy đúng đoạn mô tả TradeUS trong CV, tách từng câu ra và trả lời ba câu hỏi: **câu đó nói gì**, **kiến thức nào nằm phía sau**, và **người phỏng vấn sẽ hỏi gì tiếp**. Mọi chi tiết được đối chiếu với mã nguồn và các file 08, 09, 13, 17. Khi một câu trong CV viết gọn hơn sự thật, file này ghi rõ chỗ gọn đó để trả lời cho đúng.

---

## 0. Đoạn CV

> **Trade-US – Real-Time Crypto Analytics Platform** · Nov 2025 – Sep 2026
> Capstone, team of 3, backend & infrastructure | TypeScript, NestJS, FastAPI, RabbitMQ, MongoDB, Docker
> - Built the real-time price pipeline across 11 Dockerized services: Binance → RabbitMQ topic exchange → two Socket.IO gateways behind Nginx, one queue per gateway so every client gets every update.
> - Load-tested 1,000 WebSocket clients on one laptop: 1,154 msg/s, gateway-to-client p99 13 ms, zero errors.
> - Built a function-calling chat agent over price prediction, sentiment and news search; fixed slow news-search responses by moving a blocking embedding call off the async event loop.
> - Configured GitHub Actions CI for 4 services, automating lint and test runs (ruff, pytest, ESLint, Jest).

Bốn gạch đầu dòng ứng với bốn chủ đề: **kiến trúc hướng sự kiện**, **đo hiệu năng**, **LLM agent + lập trình bất đồng bộ**, **CI**. Phần 1–5 dưới đây giải thích kiến thức; phần 6 là bộ câu hỏi phỏng vấn.

---

## 1. Dòng tiêu đề: vai trò và tech stack

### 1.1. "Capstone, team of 3, backend & infrastructure"
Phần việc của mình: backend, hạ tầng (Docker, Nginx, RabbitMQ), CI, chat agent và đánh giá mô hình ML. Khi được hỏi "phần nào là của bạn", trả lời theo **những gì có thể giải thích đến tận chi tiết** — đừng nhận phần mình không nắm được.

### 1.2. Mỗi công nghệ dùng ở đâu

| Công nghệ | Dùng ở đâu trong dự án | Vì sao |
|---|---|---|
| **TypeScript** | api-gateway, user-service, ws-gateway, collector-price, frontend, 4 package dùng chung | Một ngôn ngữ cho cả frontend và backend Node; kiểu dùng chung (`@tradex/shared-types`) giữa client và server |
| **NestJS** | api-gateway, user-service, ws-gateway | Dependency Injection, module, guard, adapter WebSocket có sẵn; cấu trúc rõ cho nhóm nhỏ |
| **FastAPI** | 6 service Python: sentiment, prediction, email, alert, subscription, chat-agent | Hệ sinh thái ML (PyTorch, Transformers) nằm ở Python; FastAPI chạy async, tự sinh tài liệu OpenAPI, validate bằng Pydantic |
| **RabbitMQ** | Mọi luồng sự kiện: giá, sentiment, cảnh báo, email | Một nguồn – nhiều nơi nhận; tách producer khỏi consumer (file 09) |
| **MongoDB** | users, vip_requests, collected_news, sentiments, subscriptions… | Document lồng nhau, schema thay đổi nhiều trong lúc làm đồ án (file 10) |
| **Docker** | Mỗi service một image; Compose dev (16 container) và prod (17, thêm `web`) | Cả nhóm chạy cùng một môi trường bằng một lệnh |

### 1.3. "11 Dockerized services" đếm thế nào
Mười một là số **service của hệ thống** theo bảng trong `TradeUS.md`: nginx, api-gateway, user-service, ws-gateway (hai bản chạy cùng một image), collector-price, sentiment, prediction, email, symbol-alert, symbol-subscription, chat-agent. Ngoài ra còn bốn thành phần hạ tầng (RabbitMQ, MongoDB, Redis, Qdrant) và frontend. Nếu bị hỏi "11 cái là những cái nào", liệt kê được là đủ; nếu bị hỏi "bao nhiêu container", trả lời 16 ở dev và 17 ở prod.

Một chỗ CV viết gọn: không phải cả 11 service đều nằm trên **đường đi của giá**. Đường giá chỉ gồm collector-price → RabbitMQ → 2 ws-gateway → Nginx. Câu "across 11 Dockerized services" mô tả hệ thống mà pipeline nằm trong, không phải 11 chặng.

---

## 2. Gạch đầu dòng 1 — Pipeline giá realtime

### 2.1. Đường đi
Binance (WebSocket) → `collector-price` → exchange `tradex.prices` (loại topic) → queue `ws-gateway.ws-gateway-1` và `ws-gateway.ws-gateway-2` → hai ws-gateway → Socket.IO room → Nginx → trình duyệt.

### 2.2. Collector
- Mở **hai kết nối WebSocket** tới Binance Spot: kline (5 cặp × 9 khung thời gian = 45 luồng con, đăng ký bằng một lệnh SUBSCRIBE) và aggTrade (từng giao dịch đã gộp).
- **Tự dựng nến 1 giây** từ aggTrade vì Binance không có kline 1 giây trên luồng thường.
- Chuẩn hoá mọi thông điệp về một định dạng chung (mẫu Adapter), publish với routing key `price.<symbol>`, ví dụ `price.btcusdt`.
- Rớt kết nối Binance → tự nối lại sau 5 giây; rớt RabbitMQ → `amqp-client` tự nối lại và **đăng ký lại mọi subscription**.

> Lưu ý khi nói: biến môi trường trong Compose trỏ tới Binance Futures, nhưng code đang chạy dùng client **Spot**. Nếu người hỏi nhắc "futures", trả lời theo code.

### 2.3. Topic exchange
- Producer gửi vào **exchange** kèm **routing key**; exchange dựa vào **binding** để chép thông điệp vào các **queue**.
- Topic exchange cho binding dùng ký tự đại diện: `*` khớp đúng một từ, `#` khớp không hoặc nhiều từ. Gateway bind `price.#`.
- So với **fanout** (gửi mọi thứ cho mọi queue, không lọc) và **direct** (khớp chính xác, không có ký tự đại diện), topic vừa lọc được vừa mở rộng được: thêm loại sự kiện mới chỉ cần đặt routing key mới.

### 2.4. "One queue per gateway so every client gets every update" — ý quan trọng nhất
RabbitMQ có hai kiểu phân phối, khác nhau ở **số queue**:

| Cấu hình | Hành vi | Tên gọi |
|---|---|---|
| Nhiều consumer đọc **chung một queue** | Mỗi thông điệp chỉ tới **một** consumer (luân phiên) | Competing consumers — chia việc |
| Mỗi consumer **một queue riêng**, cùng bind vào exchange | Mỗi queue nhận **một bản sao** | Fan-out — phát tán |

Nếu hai gateway dùng chung một queue, mỗi cập nhật giá chỉ tới một gateway, nghĩa là khoảng một nửa số người dùng không thấy cập nhật đó. Đặt tên queue theo instance (`ws-gateway.<instance>`) biến chia việc thành fan-out.

**Chia tải nằm ở tầng kết nối, không ở tầng thông điệp.** Nginx chia *người dùng* cho hai gateway; RabbitMQ đưa *mọi thông điệp* tới cả hai gateway.

Chỗ CV viết gọn: "every client gets every update" nghĩa là mỗi client nhận mọi cập nhật **của những symbol và khung thời gian nó đã đăng ký**. Gateway nhận tất cả `price.#` rồi chỉ phát vào room khớp, ví dụ `BTCUSDT:1m`.

### 2.5. Cấu hình queue của gateway và lý do

| Thuộc tính | Giá trị | Lý do |
|---|---|---|
| durable | false | Giá cũ vô giá trị, không cần sống qua lần broker khởi động lại |
| autoDelete | true | Gateway tắt thì queue tự xoá, không ai giữ giá cho nó |
| noAck | true | Bỏ ack để đi nhanh nhất; mất vài tick giá thì tick sau đã thay |
| prefetch | 100 | Nhận theo lô, giảm số vòng giao tiếp với broker |

Ngược lại, queue email và cảnh báo là **durable + ack thủ công** vì không được mất. Nguyên tắc: **dữ liệu càng cần tươi thì càng chọn tốc độ; dữ liệu không được mất thì chọn độ bền.**

### 2.6. Socket.IO gateway
- Ba namespace: `/prices`, `/sentiment`, `/alerts`; mỗi namespace có queue riêng.
- Room theo `symbol:interval` để client chỉ nhận đúng luồng nó cần; room `all` cho client muốn nhận tất cả.
- Khi client subscribe, gateway lấy **khoảng 500 nến lịch sử** từ Binance REST gửi riêng cho client đó, để biểu đồ có dữ liệu ngay.
- Trạng thái đăng ký nằm trong **RAM của gateway**. Đây là gốc của mọi đánh đổi ở Nginx.

### 2.7. Nginx
- `ip_hash`: cùng một IP luôn về cùng một gateway (sticky session) vì gateway giữ trạng thái trong RAM, và Socket.IO long-polling cần các request sau quay về đúng gateway cũ.
- Cấu hình WebSocket: HTTP/1.1, chuyển tiếp header `Upgrade`/`Connection`, tắt buffering, timeout 3600 giây.
- Rate limit theo IP: `limit_req` 10 request/giây (burst 20), `limit_conn` 50 kết nối.
- Bug đã sửa: Nginx phân giải tên trong `upstream` lúc khởi động, nên một container vắng mặt làm Nginx không chạy được, kéo sập luôn đường WebSocket. Cách sửa: đặt địa chỉ vào biến và dùng DNS nội bộ của Docker (`127.0.0.11`) để phân giải lúc có request.

### 2.8. Điểm yếu cần tự nói ra trước

| Điểm yếu | Hướng sửa |
|---|---|
| `ip_hash` chia theo IP, không theo tải: nhiều người sau một NAT dồn vào một gateway | Gateway stateless, rồi dùng least-connections |
| Gateway restart → client mất đăng ký, phải kết nối lại và subscribe lại | Đưa đăng ký vào Redis + Socket.IO Redis adapter |
| Health của collector chỉ xét "socket còn mở"; từng có lúc ngừng publish ở mốc 52.366 thông điệp mà vẫn báo khoẻ | Health đo tiến triển: thời gian từ thông điệp cuối |
| Queue giá không bền → gateway tắt thì giá trong lúc đó mất | Có chủ đích: giá mới quan trọng hơn giá đầy đủ |

---

## 3. Gạch đầu dòng 2 — Load test 1.000 client

### 3.1. Cách đo
- Một script Node dùng `socket.io-client` mở N kết nối; mỗi client đăng ký cả 5 symbol ở khung 1 phút.
- Gateway gắn `timestamp` (thời điểm emit) vào thông điệp; client lấy thời điểm nhận trừ đi thời điểm đó, ra độ trễ.
- Mọi container và script tải chạy trên **cùng một laptop** (7 GB RAM, không GPU).
- Theo dõi broker qua giao diện quản lý RabbitMQ: số queue, số consumer, tốc độ publish/deliver, **backlog**.

### 3.2. Kết quả

| Kịch bản | Client | Thông lượng | p50 | p95 | p99 | Lỗi |
|---|---|---|---|---|---|---|
| Qua Nginx, mở dần 8 kết nối/giây | 50 | 52,8 msg/s | 2 ms | 4 ms | 5 ms | 0 |
| Thẳng vào 2 gateway | 400 | 466 msg/s | 3 ms | 6 ms | 8 ms | 0 |
| Thẳng vào 2 gateway | **1.000** | **1.154 msg/s** | **5 ms** | **10 ms** | **13 ms** | **0** |

Ở mức 1.000 client: 6 queue, 8 consumer, **backlog bằng 0**; broker nhận khoảng 118 msg/s và phát ra khoảng 235 msg/s (gấp đôi vì fan-out sang 2 gateway).

### 3.3. Kiến thức cần nắm để giải thích con số
- **Percentile**: p99 = 13 ms nghĩa là 99% thông điệp tới trong vòng 13 ms. Dùng p99 thay vì trung bình vì trung bình giấu các trường hợp chậm; người dùng cảm nhận được cái đuôi chậm.
- **Backlog = 0** là bằng chứng consumer theo kịp producer. Backlog tăng dần nghĩa là hệ thống đang chậm dần, dù độ trễ lúc đầu còn thấp.
- **Thông lượng 1.154 msg/s là tổng số thông điệp các client nhận được**, khoảng 1,15 thông điệp/giây cho mỗi client. Mức này bị quyết định bởi tần suất Binance đẩy cập nhật, không phải giới hạn của gateway. Thứ bài test đo được là: gateway phát tán ra 1.000 kết nối với tải thực tế mà không chậm, không lỗi.
- **Vì sao đánh thẳng vào gateway?** Mọi client từ một máy có cùng một IP, nên rate limit theo IP của Nginx (50 kết nối) chặn bài test, và `ip_hash` dồn hết vào một gateway (đo qua Nginx thấy 100% vào `ws-gateway-2`). Ở môi trường thật, giới hạn này áp theo từng người dùng.
- **Vì sao đo trên một máy lại hợp lệ cho độ trễ?** Gateway và client dùng chung đồng hồ hệ thống nên phép trừ thời gian chính xác. Nếu tách hai máy, phải xử lý lệch đồng hồ (NTP).

### 3.4. Những gì con số **không** nói
- "Gateway-to-client" là chặng đo được: từ lúc gateway emit đến lúc client nhận. **Không phải độ trễ từ Binance**, vì collector chưa chuyển tiếp event time gốc của Binance. Cách đo đầu–cuối: collector gắn event time của Binance vào thông điệp, harness giữ nguyên.
- 1.000 là mức **đã thử**, không phải mức giới hạn. Giới hạn thật chưa biết.
- Một máy, không phải cụm phân tán; mạng là loopback nên gần như không có độ trễ mạng thật.
- Chưa thử reconnection storm (1.000 client cùng nối lại một lúc).
- Load test chạy tay, chưa đưa vào CI.

---

## 4. Gạch đầu dòng 3 — Chat agent và bug event loop

### 4.1. Function calling là gì
LLM không tự lấy được dữ liệu mới. Function calling (tool calling) cho LLM một danh sách công cụ mô tả bằng JSON schema; LLM **không chạy công cụ** mà trả về yêu cầu "hãy gọi công cụ X với tham số Y". Chương trình chạy công cụ, gửi kết quả lại, và LLM viết câu trả lời dựa trên kết quả đó.

### 4.2. Ba công cụ

| Công cụ | Nguồn | Câu hỏi phù hợp |
|---|---|---|
| `get_prediction(symbol, interval?)` | prediction-service (LSTM) | Hướng giá, có nên mua/bán |
| `get_sentiment_summary(symbol, days?)` | sentiment-service | Tâm lý thị trường |
| `search_news(query, symbol?, limit?)` | Qdrant, collection `news_chunks` | "Đang có chuyện gì", cần dẫn tin thật (RAG) |

### 4.3. Vòng lặp agent và quyết định thiết kế
- Tối đa **3 vòng** gọi công cụ. Hết vòng mà vẫn đòi công cụ → buộc trả lời bằng kết quả đã có. Lý do: request luôn kết thúc, chi phí có trần.
- Các công cụ trong cùng một vòng chạy **song song** bằng `asyncio.gather`.
- Tắt chế độ tự gọi hàm của SDK, tự viết vòng lặp để kiểm soát số vòng, chạy song song và ghi trace. Không dùng framework agent vì luồng điều khiển chỉ vài chục dòng.
- **Công cụ không bao giờ ném lỗi**: lỗi trả về dạng `{"error": ...}` để LLM nói "không lấy được dự đoán", thay vì cả request lỗi 500.
- Làm gọn kết quả trước khi đưa cho LLM (bỏ emoji, mã màu; đổi điểm sentiment thành nhãn bullish/neutral/bearish) để ít token và ít nhiễu.
- Trả lời qua **SSE**, giữ nguyên định dạng cũ nên frontend không phải sửa. Đây là "streaming trình bày": agent viết xong toàn bộ câu trả lời rồi mới cắt theo từ gửi dần.
- Mỗi lượt ghi **trace**: công cụ nào, tham số gì, mất bao lâu, thành công hay lỗi.
- Backend dự phòng `AGENT_BACKEND=rules`: planner theo từ khoá đi **cùng đường thực thi**, dùng khi Gemini lỗi và để test toàn bộ đường ống không cần mạng.

### 4.4. Bug "news search chậm": 25 giây → 52 mili-giây

**Kiến thức nền — event loop.** FastAPI chạy trên asyncio: **một luồng** chạy một vòng lặp sự kiện, chuyển qua lại giữa các coroutine mỗi khi chúng `await` một thao tác I/O. Một coroutine chỉ nhường quyền tại điểm `await`. Nếu nó gọi một hàm **đồng bộ tốn CPU**, vòng lặp đứng yên cho tới khi hàm đó xong: mọi coroutine khác, kể cả của request khác, phải chờ.

**Triệu chứng.** `search_news` là hàm `async`, nhưng bên trong gọi đồng bộ việc nạp mô hình embedding và tính embedding cho câu hỏi. Lần gọi đầu mất khoảng 25 giây (phần lớn là nạp mô hình). Vì ba công cụ chạy song song bằng `asyncio.gather` trên cùng một vòng lặp, `get_prediction` và `get_sentiment_summary` cũng bị kẹt sau nó, dù chúng chỉ là lời gọi HTTP nhanh. Từ phía người dùng, chatbot trông như bị treo.

**Cách sửa.**
1. Đưa phần tính toán sang luồng phụ bằng `asyncio.to_thread(...)`: vòng lặp sự kiện được giải phóng, các công cụ khác và các request khác chạy tiếp. Thời gian tìm tin còn **52 ms**.
2. **Warmup lúc khởi động**: nạp sẵn bộ embedding và client Qdrant (cũng qua `to_thread`) để request đầu tiên không phải trả chi phí nạp mô hình khoảng 20 giây. Warmup lỗi thì không làm service chết; công cụ tự báo lỗi khi được gọi.
3. Bộ embedding và client Qdrant được tạo **một lần mỗi tiến trình** và dùng lại.

**Bài học:** `async def` không làm code tự thành không chặn. Một lời gọi CPU đồng bộ trong code async chặn **mọi** request khác, không chỉ request của nó.

Bug đi kèm cùng chủ đề: `/health` từng tự tạo client Qdrant thứ hai; ở chế độ nhúng Qdrant khoá thư mục dữ liệu, nên health báo lỗi giả. Bài học: health check chỉ quan sát, không cấp phát tài nguyên.

### 4.5. Giới hạn phải nói trung thực
**Vòng gọi Gemini thật chưa từng chạy end-to-end**, vì khoá Gemini bị khoá trong giai đoạn làm phần này. Đã chạy thật: ba công cụ, truy xuất Qdrant, trace, streaming SSE (qua planner theo luật), và bộ test. Nếu được yêu cầu demo, nói rõ điều này trước. Ngoài ra, chất lượng câu trả lời phụ thuộc vào dự đoán và sentiment, vốn chưa thắng baseline (file 11, 12).

---

## 5. Gạch đầu dòng 4 — GitHub Actions CI

### 5.1. Cấu hình
- Chạy khi có pull request vào `main` và khi push lên `main`.
- `concurrency` với `cancel-in-progress`: push mới vào cùng PR **huỷ lần chạy đang dở** thay vì xếp hàng.
- Bốn job chạy song song, mỗi job một service:

| Job | Lint | Test |
|---|---|---|
| prediction-service | ruff trên module chỉ báo, harness đánh giá, file test | pytest: 17 test chỉ báo |
| chat-agent-service | ruff trên app, scripts, tests | pytest: khoảng 46 hàm test (57 trường hợp khi tính tham số hoá); Qdrant nhúng + embedding giả |
| sentiment-service | ruff trên phần ML, eval, training | pytest: 14 test backend cục bộ |
| user-service | ESLint ở chế độ chỉ báo cáo | Jest |

### 5.2. Các quyết định đáng nói
- **Chỉ chạy test kín (hermetic)**: không MongoDB, RabbitMQ, khoá API hay tải mô hình. CI nhanh, ổn định, không cần secret. Test lúc qua lúc trượt còn tệ hơn không có test.
- **Suite cần hạ tầng bị loại theo đường dẫn**, ghi rõ trong file workflow, không âm thầm skip, để ai đọc cũng thấy cái gì chưa được phủ.
- **Lint theo phạm vi**: mã cũ đầy cảnh báo; bật lint chặn toàn bộ thì CI đỏ vĩnh viễn và không ai nhìn nữa. Python chỉ lint chặn trên file mới/đang test. user-service có khoảng 490 cảnh báo tồn đọng nên ESLint chạy `continue-on-error`: vẫn hiện trong log nhưng không chặn merge.
- **CI báo cáo, không sửa**: script lint của package có `--fix`, nên CI gọi ESLint trực tiếp không kèm cờ đó.
- **Thiết kế để test được**: tách code chỉ báo khỏi PyTorch, import torch lười, planner theo luật đi cùng đường với Gemini, Qdrant nhúng + embedding giả.
- **CI phát hiện ngay lần đầu chạy**: test mặc định của NestJS vẫn kiểm tra `"Hello World!"`, chưa từng được chạy. Test không được chạy thì không phải là độ phủ.

### 5.3. Còn thiếu
7/11 service chưa có job CI; không có integration test liên service, E2E, load test hay kiểm tra build Docker trong CI; chưa có bước deploy tự động (đây là CI, không phải CD).

---

## 6. Câu hỏi phỏng vấn

Câu hỏi đi từ dễ đến khó trong từng nhóm. Gợi ý trả lời là ý chính, không phải câu trả lời để học thuộc. Nên tự trả lời trước, sau đó mới đọc gợi ý.

### 6.1. Mở đầu và vai trò

**1. Giới thiệu dự án trong 60 giây.**
> Nền tảng phân tích crypto realtime: giá Binance đẩy lên biểu đồ mỗi giây, kèm sentiment tin tức, dự đoán LSTM, chat agent, cảnh báo. Kiến trúc microservices hướng sự kiện: 11 service, RabbitMQ ở giữa, chạy bằng Docker Compose. Phần của mình là backend và hạ tầng: pipeline giá, gateway, Nginx, CI, đánh giá mô hình. Đồ án nhóm 3 người, chưa phục vụ người dùng thật.

**2. Trong nhóm 3 người, phần nào chính xác là của bạn?**
> Pipeline giá (collector → RabbitMQ → ws-gateway → Nginx), cấu hình Docker/Nginx, CI, chat agent service, harness đánh giá mô hình. Nói cụ thể từng phần, và nói rõ phần nào không phải của mình.

**3. Khó khăn lớn nhất là gì?**
> Chọn một chuyện có số liệu: bug event loop (25 s → 52 ms), hoặc Nginx sập cả đường WebSocket chỉ vì một container vắng mặt. Kể theo trình tự: triệu chứng → tìm nguyên nhân → sửa → bài học.

**4. Nếu làm lại từ đầu, bạn sẽ đổi gì?**
> Gateway stateless ngay từ đầu (Redis adapter) để khỏi phụ thuộc `ip_hash`; health check đo tiến triển; metrics và tracing từ ngày đầu; không bao giờ ghi credential vào config mặc định.

### 6.2. Tech stack — cơ bản

**5. Vì sao TypeScript thay vì JavaScript?**
> Kiểu tĩnh bắt lỗi lúc biên dịch; kiểu dùng chung giữa frontend và backend qua `@tradex/shared-types`; refactor an toàn hơn trong monorepo.

**6. NestJS khác Express thế nào?**
> NestJS chạy trên Express (hoặc Fastify) nhưng thêm cấu trúc: module, Dependency Injection, decorator, guard, pipe, interceptor, adapter WebSocket. Express tự do hơn nhưng nhóm phải tự đặt quy ước.

**7. Dependency Injection là gì? NestJS làm thế nào?**
> Lớp không tự tạo phụ thuộc mà được container truyền vào qua constructor. NestJS đọc kiểu tham số constructor, tìm provider đã đăng ký trong module và tiêm vào. Lợi ích: dễ thay bằng bản giả khi test, giảm phụ thuộc chặt.

**8. Vì sao backend có cả Node lẫn Python?**
> Node/NestJS hợp với I/O nhiều kết nối (WebSocket, gateway); ML (PyTorch, Transformers) nằm ở Python. Microservices cho phép mỗi service chọn ngôn ngữ phù hợp; RabbitMQ và HTTP là ngôn ngữ chung. Cái giá: hai bộ công cụ, kiểu thông điệp không được kiểm tra chéo giữa TS và Python.

**9. FastAPI có gì hơn Flask?**
> Hỗ trợ async gốc, validate request/response bằng Pydantic từ type hint, tự sinh OpenAPI. Flask đồng bộ theo mặc định.

**10. Vì sao chọn MongoDB thay vì PostgreSQL?**
> Dữ liệu dạng document (tin tức, kết quả sentiment có mảng cảm xúc lồng nhau), schema đổi nhiều trong đồ án. Cái giá: ít ràng buộc toàn vẹn, join khó. Nếu có dữ liệu giao dịch tiền thật thì nên chọn quan hệ.

**11. Docker image khác container thế nào? Docker Compose để làm gì?**
> Image là bản đóng gói chỉ đọc; container là một tiến trình chạy từ image. Compose khai báo nhiều container, mạng, volume, biến môi trường và thứ tự khởi động trong một file, chạy cả hệ thống bằng một lệnh.

### 6.3. Pipeline realtime — cơ bản

**12. WebSocket khác HTTP thế nào? Vì sao giá dùng WebSocket?**
> HTTP là hỏi–đáp, client phải hỏi mới có. WebSocket là kết nối hai chiều lâu dài sau một lần "upgrade", server chủ động đẩy. Giá đổi liên tục nên cần server đẩy; polling tốn request và trễ hơn.

**13. Socket.IO khác WebSocket thuần thế nào?**
> Socket.IO là thư viện trên WebSocket: tự kết nối lại, fallback long-polling, namespace, room, sự kiện có tên, ack. Cái giá: client và server phải cùng dùng Socket.IO, không nói chuyện được với client WebSocket thuần.

**14. Message broker là gì? Vì sao không để collector gọi HTTP thẳng tới gateway?**
> Broker là trung gian nhận và phân phối thông điệp. Gọi thẳng thì collector phải biết mọi gateway, chờ từng gateway, và gateway chết làm collector lỗi. Với broker: publish một lần, không biết ai nghe; thêm consumer chỉ là thêm queue; consumer chậm thì queue của nó dài ra, không chặn producer.

**15. Exchange, queue, binding, routing key là gì?**
> Producer gửi vào exchange kèm routing key; binding là luật "routing key khớp mẫu này thì chép vào queue kia"; consumer đọc từ queue.

**16. Nginx đóng vai trò gì?**
> Cửa vào duy nhất (reverse proxy): định tuyến `/api` → api-gateway, `/socket.io/` → ws-gateway, `/` → Next.js; cân bằng tải hai gateway; rate limit.

### 6.4. Pipeline realtime — trung cấp

**17. So sánh topic, fanout, direct exchange. Vì sao chọn topic?**
> Fanout: mọi queue nhận mọi thứ. Direct: khớp chính xác routing key. Topic: khớp theo mẫu với `*` và `#`. Topic cho phép consumer chọn nhóm sự kiện (`price.#`, `sentiment.alert.#`) và thêm loại sự kiện mới không cần sửa consumer cũ.

**18. Vì sao mỗi gateway một queue? Dùng chung thì sao?**
> Dùng chung thì RabbitMQ chia luân phiên (competing consumers): mỗi cập nhật chỉ tới một gateway, một nửa người dùng không thấy. Mỗi gateway một queue thì mỗi queue nhận một bản sao (fan-out). Chia tải nằm ở Nginx (kết nối), không ở RabbitMQ (thông điệp).

**19. Khi nào thì *nên* dùng chung một queue?**
> Khi nhiều worker chia một việc và mỗi việc chỉ được làm một lần, ví dụ hai bản email-service nên chung `email.send.queue` để mỗi email chỉ gửi một lần.

**20. Queue giá của gateway không bền, không ack. Có nguy hiểm không?**
> Có chủ đích. Giá cũ vô giá trị; tick sau thay tick trước. Bỏ ack và bỏ ghi đĩa để nhanh nhất. Ngược lại, queue email và cảnh báo durable + ack thủ công vì không được mất. Không có cấu hình đúng chung cho mọi queue.

**21. Prefetch là gì? Vì sao gateway đặt 100?**
> Số thông điệp tối đa broker giao cho consumer khi chưa ack. Cao thì nhận theo lô, ít vòng giao tiếp; thấp thì phân phối đều hơn giữa các consumer. Với noAck thì prefetch gần như không có tác dụng giới hạn; nó quan trọng ở các consumer ack thủ công.

**22. Room trong Socket.IO là gì? Vì sao room theo `symbol:interval`?**
> Room là nhóm socket để gửi một lần tới nhiều client. Theo cả interval để người xem nến 1 phút không nhận cập nhật nến 1 ngày, giảm băng thông và công xử lý phía trình duyệt.

**23. Vì sao gửi 500 nến lịch sử khi subscribe?**
> Biểu đồ có dữ liệu ngay thay vì trống chờ nến mới. Lấy thẳng từ Binance REST, không lưu DB riêng: luôn đúng, không phải đồng bộ. Cái giá: phụ thuộc Binance và rate limit REST của Binance.

**24. Vì sao Nginx dùng `ip_hash`? Cái giá là gì?**
> Gateway giữ đăng ký trong RAM; long-polling của Socket.IO cần các request sau về đúng gateway cũ. `ip_hash` cho sticky session không cần kho phiên chung. Cái giá: chia theo IP không theo tải (NAT dồn một gateway; khi load test qua Nginx, 100% vào `ws-gateway-2`), gateway chết thì client mất đăng ký.

**25. Cấu hình gì để Nginx proxy được WebSocket?**
> HTTP/1.1, chuyển tiếp `Upgrade` và `Connection` (dùng `map` để chọn `upgrade` hay `close`), tắt buffering, timeout dài (3600 s) để kết nối không bị cắt khi im lặng.

**26. Nginx không khởi động vì một service chết — vì sao và sửa thế nào?**
> Nginx phân giải tên trong `upstream` lúc đọc cấu hình; tên không tồn tại thì từ chối chạy. Sửa: đặt địa chỉ vào biến + `resolver 127.0.0.11` (DNS của Docker) để phân giải lúc request; service thiếu chỉ làm route của nó trả 502. Bài học: thành phần dùng chung không được biến lỗi một service thành lỗi toàn hệ thống.

### 6.5. Pipeline realtime — nâng cao

**27. Làm sao để bỏ `ip_hash` và scale lên 10 gateway?**
> Biến gateway thành stateless: đưa đăng ký vào Redis, dùng Socket.IO Redis adapter để emit vào room được phát qua mọi gateway; bắt buộc transport WebSocket (bỏ long-polling) hoặc vẫn giữ sticky cho giai đoạn handshake. Khi đó dùng được least-connections. Lưu ý: với adapter, mỗi gateway có thể không cần tiêu thụ `price.#` nữa, hoặc vẫn tiêu thụ và chỉ emit local — phải chọn một để tránh gửi trùng.

**28. Với 10 gateway, mỗi gateway một queue nghĩa là RabbitMQ chép mỗi thông điệp 10 lần. Có vấn đề không?**
> Lưu lượng đầu vào nhỏ (khoảng 118 msg/s), nên 10 bản sao vẫn nhẹ với RabbitMQ. Vấn đề thật nằm ở chỗ khác: gateway nhận cả `price.#` rồi lọc ở RAM. Khi số symbol tăng, nên bind hẹp theo symbol mà gateway thực sự có client đăng ký, hoặc đưa interval vào routing key.

**29. Thông điệp có đến đúng thứ tự không?**
> Trong một queue với một consumer, RabbitMQ giữ thứ tự FIFO. Frontend vẫn tự bảo vệ: so thời điểm mở nến, không mới hơn thì cập nhật nến cuối, mới hơn thì thêm nến. Đảm bảo thứ tự giữa nhiều queue thì không có.

**30. RabbitMQ chết thì sao?**
> Collector và gateway tự kết nối lại (`amqp-client`: gateway thử 10 lần, mỗi lần cách 5 s) và tự đăng ký lại subscription. Giá trong thời gian đó mất (đúng thiết kế); cảnh báo và email nằm trong queue durable nên còn. Điểm yếu: RabbitMQ là một node, chưa có cluster/quorum queue.

**31. Consumer chậm hơn producer thì chuyện gì xảy ra?**
> Queue của consumer đó dài ra (backpressure), producer không bị chặn. Không xử lý thì RAM của broker tăng. Cách xử lý cho giá: đặt `x-max-length` hoặc TTL để bỏ thông điệp cũ — đúng như queue của prediction-service có TTL 60 s.

**32. Thông điệp hỏng (JSON sai) được xử lý thế nào?**
> `amqp-client` nack không requeue, tránh poison message lặp vô hạn. Đúng hơn là thêm dead-letter queue để giữ lại thông điệp lỗi cho việc điều tra — chưa cấu hình.

**33. Kafka có hợp hơn RabbitMQ ở đây không?**
> Kafka mạnh khi cần lưu log lâu dài, replay, thông lượng rất lớn, partition theo key. Ở đây lưu lượng nhỏ, cần routing linh hoạt theo mẫu và queue tạm theo instance: RabbitMQ đơn giản hơn. Nếu sau này cần replay giá để backtest hoặc huấn luyện, Kafka (hoặc RabbitMQ Streams) đáng cân nhắc.

**34. Health check của collector báo khoẻ trong khi đã ngừng publish. Thiết kế health check đúng thế nào?**
> Phân biệt liveness (tiến trình còn sống) và readiness (sẵn sàng phục vụ). Với collector, "khoẻ" phải có nghĩa là "đã publish trong N giây gần nhất": lưu thời điểm thông điệp cuối, quá ngưỡng thì báo không khoẻ để orchestrator khởi động lại. Kết hợp metrics để cảnh báo.

### 6.6. Load test — cơ bản và trung cấp

**35. Bạn đo những gì, bằng công cụ gì?**
> Script Node với `socket.io-client` mở N kết nối, mỗi client đăng ký 5 symbol khung 1 phút. Đo: số kết nối thành công/thất bại, thông lượng nhận, độ trễ p50/p95/p99 (thời điểm nhận trừ timestamp gateway gắn lúc emit), và backlog trên giao diện quản lý RabbitMQ.

**36. p99 là gì? Vì sao báo p99 thay vì trung bình?**
> 99% thông điệp tới trong vòng 13 ms. Trung bình giấu đuôi chậm; với nhiều thông điệp mỗi phiên, gần như người dùng nào cũng gặp đuôi đó.

**37. "Gateway-to-client latency" là đo chặng nào? Vì sao không đo từ Binance?**
> Từ lúc gateway emit tới lúc client nhận: gồm serialize Socket.IO và chặng mạng. Không đo từ Binance vì collector chưa chuyển tiếp event time gốc. Muốn đo đầu–cuối: collector gắn event time của Binance, harness giữ nguyên.

**38. Vì sao load test đánh thẳng vào gateway, bỏ qua Nginx?**
> Mọi client từ một máy có chung một IP: `limit_conn` 50 chặn bài test, và `ip_hash` dồn hết vào một gateway. Thực tế giới hạn áp theo từng người dùng. Kịch bản qua Nginx (50 client) vẫn được đo riêng để chứng minh đường đầy đủ hoạt động.

**39. Backlog bằng 0 chứng minh điều gì?**
> Consumer theo kịp producer suốt bài test. Nếu backlog tăng dần, độ trễ sẽ tăng theo thời gian dù lúc đầu thấp.

**40. Broker nhận 118 msg/s nhưng phát ra 235 msg/s — vì sao?**
> Fan-out: mỗi thông điệp được chép vào hai queue của hai gateway.

### 6.7. Load test — nâng cao (câu bẫy)

**41. 1.154 msg/s cho 1.000 client là khoảng 1 thông điệp/giây mỗi client. Như vậy có gọi là tải không?**
> Thừa nhận thẳng: tần suất mỗi client do Binance quyết định, không phải do bài test đẩy lên. Bài test chứng minh gateway phát tán ra 1.000 kết nối đồng thời ở tải thực tế mà không chậm, không lỗi. Muốn tìm trần thì phải bơm thông điệp tổng hợp với tốc độ tăng dần, hoặc tăng số client đến khi p99 hay tỉ lệ lỗi vỡ.

**42. Script tải và hệ thống chạy cùng một máy — kết quả có bị sai lệch không?**
> Có hai chiều. Script tải tranh CPU với gateway, nên con số có thể bi quan hơn thực tế. Mạng là loopback, gần như không có độ trễ mạng, nên con số độ trễ lạc quan hơn thực tế. Điểm lợi: cùng đồng hồ nên phép trừ thời gian chính xác. Muốn đo nghiêm túc: tách máy tải, đồng bộ NTP, hoặc đo bằng một đồng hồ chung.

**43. Vì sao không nói "hệ thống chịu được 1.000 client"?**
> Vì 1.000 là mức đã thử, không phải mức đã vỡ. Nói đúng là "đã thử 1.000 client, không lỗi, p99 13 ms"; giới hạn thật chưa biết.

**44. Muốn biết giới hạn thật, bạn làm gì tiếp?**
> Tăng dần số client và tần suất thông điệp, ghi CPU/RAM của gateway, event loop lag của Node, p99 và tỉ lệ lỗi; dừng khi một chỉ số vượt ngưỡng (ví dụ p99 > 100 ms). Thử thêm reconnection storm: ngắt và nối lại hàng nghìn client cùng lúc.

**45. Nút thắt đầu tiên của một Socket.IO gateway thường là gì?**
> CPU cho serialize và gửi gói tới từng socket (Node chạy một luồng chính), rồi RAM cho mỗi kết nối, rồi giới hạn file descriptor của hệ điều hành. Có thể giảm bằng cách gửi theo lô, nén, hoặc dùng nhiều tiến trình/nhiều gateway.

**46. Vì sao chỉ có một lần thử với Nginx mà phải "mở dần 8 kết nối/giây"?**
> `limit_req` 10 request/giây (burst 20) áp lên cả request handshake. Lần đầu mở 50 kết nối cùng lúc, tất cả bị từ chối; phải giãn tốc độ mở. Điều này chứng minh rate limit có tác dụng thật.

### 6.8. Chat agent — cơ bản

**47. Function calling là gì? LLM có tự chạy công cụ không?**
> Không. LLM nhận mô tả công cụ dạng JSON schema và trả về yêu cầu gọi công cụ kèm tham số; chương trình chạy công cụ rồi gửi kết quả lại cho LLM viết câu trả lời.

**48. Vì sao cần agent thay vì gọi thẳng LLM?**
> LLM trả lời từ dữ liệu huấn luyện cũ và có thể bịa tin. Agent lấy dữ liệu hiện tại của hệ thống (dự đoán, sentiment, tin thật) để câu trả lời có căn cứ.

**49. RAG là gì? Ở đây RAG nằm ở đâu?**
> Retrieval-Augmented Generation: tìm tài liệu liên quan rồi đưa vào ngữ cảnh để LLM dựa vào. Ở đây là công cụ `search_news`: embed câu hỏi, tìm vector gần nhất trong Qdrant, trả về tiêu đề, link, tóm tắt.

**50. Embedding là gì? Vì sao tìm theo vector thay vì theo từ khoá?**
> Embedding biến văn bản thành vector sao cho câu cùng nghĩa nằm gần nhau. Tìm theo vector bắt được câu cùng nghĩa khác chữ ("BTC lao dốc" ↔ "Bitcoin giảm mạnh"). Cái giá: cần mô hình embedding, khó giải thích vì sao một kết quả được chọn.

**51. Vì sao dùng SSE cho chat mà không dùng WebSocket?**
> Chỉ cần một chiều server → client cho một câu trả lời chảy ra dần; SSE là HTTP thường, đi qua proxy dễ, tự kết nối lại. Chat không cần kênh hai chiều lâu dài.

### 6.9. Chat agent — trung cấp

**52. Vì sao giới hạn 3 vòng gọi công cụ?**
> Một mô hình bối rối có thể gọi công cụ mãi. Giới hạn đảm bảo request luôn kết thúc và chi phí có trần. Hết vòng thì buộc trả lời bằng kết quả đã có.

**53. Vì sao công cụ không bao giờ ném lỗi?**
> Lỗi trả về dạng dữ liệu để LLM nói "không lấy được dự đoán lúc này" và vẫn trả lời bằng hai công cụ còn lại. Một service phụ thuộc chết không kéo theo cả tính năng chat; câu trả lời xuống cấp thay vì lỗi 500.

**54. Làm sao biết agent có thật sự gọi công cụ hay chỉ bịa?**
> Trace mỗi lượt: công cụ nào, tham số gì, mất bao lâu, kết quả. System prompt yêu cầu dẫn nguyên văn tiêu đề tin từ `search_news`, không tự bịa. Kiểm tra bằng log, không bằng cách tin câu văn.

**55. Backend `rules` để làm gì?**
> Planner theo từ khoá dùng khi không có hoặc lỗi Gemini; đi cùng đường thực thi (gọi công cụ, trace, SSE) nên test được cả đường ống không cần mạng. Câu trả lời ghi rõ không có LLM viết.

**56. Vì sao tự viết vòng lặp agent thay vì dùng LangChain?**
> Luồng điều khiển chỉ vài chục dòng; tự viết thì kiểm soát được số vòng, chạy song song, trace, và test dễ. Framework thêm lớp trừu tượng và phụ thuộc mà dự án không cần.

### 6.10. Chat agent và event loop — nâng cao

**57. Kể lại bug 25 giây → 52 mili-giây.**
> `search_news` là `async def` nhưng gọi đồng bộ việc nạp mô hình và tính embedding. Lần gọi đầu khoảng 25 s, chặn vòng lặp sự kiện, nên hai công cụ còn lại chạy song song bằng `asyncio.gather` và mọi request khác cũng đứng chờ. Sửa: đưa phần tính toán vào `asyncio.to_thread` → 52 ms; thêm warmup lúc khởi động để request đầu không trả chi phí nạp mô hình; một embedder và một client Qdrant mỗi tiến trình.

**58. Event loop của asyncio hoạt động thế nào? Vì sao một hàm đồng bộ lại chặn mọi request?**
> Một luồng chạy vòng lặp, chuyển giữa các coroutine **chỉ tại điểm `await`**. Hàm đồng bộ tốn CPU không có điểm `await` nào, nên vòng lặp không thể chuyển sang coroutine khác cho tới khi hàm xong. Mọi request do tiến trình đó phục vụ cùng chờ.

**59. Làm sao bạn tìm ra nguyên nhân?**
> Trace của agent cho thấy thời gian từng công cụ: `search_news` mất hàng chục giây, và các công cụ HTTP nhanh cũng kết thúc cùng lúc với nó — dấu hiệu chúng bị kẹt chứ không tự chậm. Đọc code thấy lời gọi đồng bộ trong hàm async. Có thể xác nhận thêm bằng chế độ debug của asyncio (cảnh báo callback chạy quá lâu) hoặc đo event loop lag.

**60. `asyncio.to_thread` khác `run_in_executor` và khác multiprocessing thế nào?**
> `to_thread` là cách gọn của `run_in_executor` với thread pool mặc định. Cả hai chạy trong luồng phụ cùng tiến trình. Multiprocessing chạy ở tiến trình khác, tránh hẳn GIL nhưng tốn RAM (mỗi tiến trình nạp lại mô hình) và phải serialize dữ liệu qua lại.

**61. Python có GIL. Đưa việc CPU sang luồng phụ có thật sự giúp không?**
> Có, vì hai lý do. Mục tiêu chính là giải phóng event loop, không phải chạy CPU song song. Và các thư viện tính toán (PyTorch, NumPy, tokenizer viết bằng Rust) nhả GIL khi chạy phần lõi native, nên luồng chính vẫn chạy tiếp được. Nếu tải embedding lớn và liên tục, nên tách thành service riêng hoặc dùng process pool.

**62. Vì sao cần warmup lúc khởi động khi đã có `to_thread`?**
> `to_thread` làm request khác không bị chặn, nhưng request đầu tiên vẫn phải chờ khoảng 20 s nạp mô hình — trông như chatbot treo. Warmup trả chi phí đó lúc khởi động. Warmup lỗi thì không làm service chết; công cụ tự thử lại khi được gọi.

**63. Có cách nào khác để tránh bug này từ đầu?**
> Quy ước: trong `async def` chỉ `await` thư viện async; mọi thư viện đồng bộ nặng phải bọc trong `to_thread`. Hoặc khai báo endpoint bằng `def` thường để FastAPI tự chạy trong thread pool. Hoặc gọi API embedding qua HTTP client async. Bật asyncio debug trong test để bắt lời gọi chặn lâu.

**64. Health check tạo client Qdrant thứ hai gây lỗi giả — bài học là gì?**
> Qdrant chế độ nhúng khoá thư mục dữ liệu; client thứ hai đụng khoá. Health check phải quan sát tài nguyên đã có, không tự cấp phát tài nguyên mới.

**65. Streaming ở đây có phải streaming token từ LLM không?**
> Không. Agent viết xong cả câu trả lời rồi cắt theo từ, gửi cách nhau 12 ms. Lý do: có vòng gọi công cụ thì không biết trước vòng nào là vòng cuối. Cái giá: thời gian tới chữ đầu tiên bằng thời gian tạo cả câu trả lời. Cách cải thiện: stream token thật ở vòng cuối.

**66. Gemini thật đã chạy chưa?**
> Chưa end-to-end, vì khoá Gemini bị khoá trong giai đoạn làm phần này. Đã chạy thật: công cụ, truy xuất Qdrant, trace, SSE qua planner theo luật, bộ test. Nói điều này trước khi được hỏi.

**67. Đánh giá chất lượng câu trả lời của agent thế nào?**
> Hiện chưa có bộ đánh giá. Cách làm: bộ câu hỏi cố định có đáp án kỳ vọng về công cụ được gọi (đo độ chính xác chọn công cụ), kiểm tra tiêu đề tin được trích có thật trong Qdrant (đo bịa), đo độ trễ và số token mỗi câu.

### 6.11. CI — cơ bản

**68. CI khác CD thế nào? Dự án có CD không?**
> CI tự động build/lint/test mỗi thay đổi; CD tự động deploy. Dự án mới có CI; deploy làm tay theo `docs/deployment.md`.

**69. Workflow chạy khi nào?**
> Mỗi pull request vào `main` và mỗi push lên `main`. Push mới vào cùng PR huỷ lần chạy đang dở (`concurrency` + `cancel-in-progress`).

**70. Ruff, pytest, ESLint, Jest mỗi cái làm gì?**
> Ruff: lint (và format) Python, rất nhanh vì viết bằng Rust. pytest: chạy test Python. ESLint: lint TypeScript/JavaScript. Jest: chạy test TypeScript.

### 6.12. CI — trung cấp và nâng cao

**71. Test "hermetic" là gì? Vì sao CI chỉ chạy loại đó?**
> Test không phụ thuộc gì bên ngoài: không DB, broker, khoá API, mạng. Nhanh, ổn định, không cần secret. Test lúc qua lúc trượt làm mọi người bỏ qua CI.

**72. Không có MongoDB trên CI thì những gì không được test?**
> Các suite cần MongoDB/RabbitMQ thật, bị loại theo đường dẫn ghi rõ trong workflow để ai cũng thấy. Cách bổ sung: job integration dùng service container của GitHub Actions hoặc Testcontainers.

**73. Vì sao lint của user-service chạy `continue-on-error`? Như vậy có vô nghĩa không?**
> Có khoảng 490 cảnh báo tồn đọng, phần lớn do dữ liệu Mongoose không có kiểu. Bật chặn thì CI đỏ vĩnh viễn và mọi người phớt lờ. Chế độ chỉ báo cáo giữ cảnh báo hiện trong log; khi dọn xong thì bỏ cờ. Tốt hơn nữa: chỉ chặn cảnh báo **mới** (lint trên file thay đổi, hoặc baseline).

**74. Vì sao CI gọi ESLint trực tiếp thay vì `npm run lint`?**
> Script npm có `--fix`. CI phải báo lỗi, không âm thầm sửa trên máy CI rồi cho qua.

**75. CI bắt được lỗi gì đáng kể ngay lần đầu?**
> Test mặc định của NestJS vẫn kiểm tra `"Hello World!"` — chưa từng được chạy. Bài học: test không được chạy thì không phải là độ phủ.

**76. Vì sao chỉ 4/11 service có CI? Ưu tiên thêm service nào?**
> Bắt đầu từ service có test hermetic sẵn hoặc dễ viết. Tiếp theo nên là ws-gateway và collector-price (đường giá là phần quan trọng nhất), rồi api-gateway (xác thực). Thêm kiểm tra build Docker cho mọi service để bắt lỗi kiểu "hai bản NestJS trong image".

**77. Monorepo có Turborepo — làm sao để CI chỉ chạy job của phần thay đổi?**
> GitHub Actions có `paths` filter theo thư mục; Turborepo có `--filter` theo thay đổi kể từ một commit và cache kết quả task. Lưu ý package dùng chung: đổi `amqp-client` thì phải chạy lại mọi service phụ thuộc.

**78. Làm sao phát hiện thay đổi định dạng thông điệp giá làm hỏng consumer Python?**
> Hiện không có — chỉ có kiểu TypeScript dùng chung, phía Python không kiểm tra. Cách làm: schema thông điệp (JSON Schema) làm nguồn duy nhất, sinh kiểu cho cả hai phía, và contract test trên CI.

### 6.13. Câu hỏi xuyên suốt và câu hỏi khó chịu

**79. Hệ thống có sẵn sàng cho production không?**
> Không. Thiếu metrics/tracing/alerting; backend tin tưởng gateway (gọi thẳng backend là bỏ qua xác thực); CI chưa phủ hết; RabbitMQ một node; gateway giữ trạng thái. Kể được danh sách và thứ tự sửa là điểm cộng.

**80. Nếu mai có 50.000 người dùng thì cái gì vỡ trước?**
> Gateway (giữ trạng thái + `ip_hash` + một máy) và Nginx một node. Thứ tự: gateway stateless + Redis adapter, nhiều gateway sau load balancer, RabbitMQ cluster, metrics để biết chỗ nghẽn thật thay vì đoán.

**81. Microservices cho đồ án 3 người có phải là over-engineering?**
> Phần lớn có. Monolith đơn giản hơn để phát triển và debug. Lý do hợp lệ: ML ở Python còn realtime ở Node; luồng giá một nguồn nhiều nơi nhận hợp với broker; và mục tiêu học kiến trúc phân tán. Dự án đi từ monolith → microservices → event-driven. Thừa nhận cái giá: Compose 16 container, debug liên service khó, chưa có tracing.

**82. Credential bị commit vào repo — bạn xử lý thế nào?**
> Xoá khỏi code và chuyển sang biến môi trường chưa đủ, vì lịch sử Git vẫn còn. Phải **thu hồi** credential (Gmail app password, Gemini key) và cấp cái mới. Phòng ngừa: secret scanning, pre-commit hook, không bao giờ đặt secret làm giá trị mặc định.

**83. Mô hình LSTM và sentiment không thắng baseline — vậy chat agent đưa lời khuyên dựa trên cái gì?**
> Thừa nhận: agent chỉ tốt bằng dữ liệu nó nhận. Câu trả lời luôn kèm lưu ý không phải lời khuyên tài chính. Giá trị của phần agent nằm ở kiến trúc (tool calling, RAG, xuống cấp an toàn, trace), không ở chất lượng dự đoán. Chi tiết đánh giá ở file 11, 12.

---

## 7. Mẹo trả lời

- **Nói con số kèm điều kiện đo**: "1.000 client, một laptop, độ trễ từ gateway tới client". Người phỏng vấn tin con số có điều kiện hơn con số tròn.
- **Tự nói giới hạn trước khi bị hỏi**: `ip_hash`, độ trễ không phải đầu–cuối, Gemini chưa chạy thật. Điều này cho thấy hiểu hệ thống, không phải học thuộc.
- **Mỗi lựa chọn đi kèm cái giá**: "chọn X thay vì Y vì Z, cái giá là W".
- **Kể bug theo trình tự**: triệu chứng → giả thuyết → bằng chứng → cách sửa → con số trước/sau → bài học.

Xem thêm: file 08 (realtime), 09 (RabbitMQ), 13 (chat agent), 17 (CI), 21 (câu hỏi ôn tập chung), `docs/interview/07-interview-qa.md` (bản tiếng Anh).
