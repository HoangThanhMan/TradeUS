# 12 — Dự đoán giá bằng LSTM

File này đi từ kiến thức nền về chuỗi thời gian, qua cách mô hình được huấn luyện và phục vụ, đến kết quả đánh giá trung thực và các lỗi đã phát hiện.

---

## Phần A — Kiến thức nền

### 1. Vì sao dự đoán giá khó
Giá tài sản gần với một "bước đi ngẫu nhiên": thay đổi của giờ tới phụ thuộc rất ít vào lịch sử. Thị trường lớn như BTC có rất nhiều người tham gia, mọi quy luật dễ thấy thường đã bị khai thác hết. Vì vậy **câu hỏi đúng không phải "mô hình dự đoán chính xác không?" mà là "mô hình có tốt hơn cách đoán ngây thơ không?"**.

### 2. Vì sao dự đoán log return thay vì giá
- **Giá tuyệt đối không dừng (non-stationary)**: BTC từ 20.000 lên 100.000 USD — phân phối giá thay đổi theo thời gian, mô hình học trên giá cũ không áp được cho giá mới.
- **Log return** = logarit của (giá đóng nến này / giá đóng nến trước). Nó xấp xỉ phần trăm thay đổi, dao động quanh 0, có phân phối ổn định hơn nhiều theo thời gian.
- Log return cộng được qua nhiều bước, và quy ngược ra giá đơn giản: giá kế tiếp = giá hiện tại × e^(log return dự đoán).

### 3. Vì sao dùng RobustScaler
Mạng nơ-ron học tốt hơn khi các đặc trưng có cùng thang đo. Crypto có nhiều **cú bơm/xả bất thường** (outlier). RobustScaler chuẩn hoá bằng **trung vị và khoảng tứ phân vị** thay vì trung bình và độ lệch chuẩn, nên vài điểm cực đoan không kéo lệch cả thang đo.

### 4. Cửa sổ trượt
Mô hình nhìn **24 nến gần nhất** (với khung 1 giờ là một ngày) để dự đoán nến thứ 25. Mỗi mẫu huấn luyện là một cửa sổ 24 bước × 6 đặc trưng.

### 5. LSTM là gì và vì sao chọn
LSTM (Long Short-Term Memory) là mạng hồi quy xử lý chuỗi từng bước, có một "trạng thái nhớ" được điều khiển bởi ba cổng:
- **cổng quên**: bỏ bớt thông tin cũ không còn liên quan;
- **cổng vào**: quyết định ghi thông tin mới nào vào bộ nhớ;
- **cổng ra**: quyết định phần nào của bộ nhớ dùng cho đầu ra hiện tại.

Nhờ các cổng, LSTM tránh được vấn đề "quên mất" thông tin ở đầu chuỗi mà mạng hồi quy đơn giản gặp phải.

**Vì sao chọn LSTM** (thay vì ARIMA, XGBoost, Transformer):
- Xử lý tự nhiên dữ liệu chuỗi nhiều đặc trưng.
- Nhỏ, huấn luyện nhanh trên Colab, suy luận nhanh trên CPU.
- Phổ biến trong các nghiên cứu dự đoán giá — phù hợp mục tiêu học thuật.
- Transformer cần nhiều dữ liệu hơn; ARIMA chỉ dùng được một chuỗi, khó đưa sentiment và chỉ báo vào.

---

## Phần B — Huấn luyện (notebook `train_v3.ipynb`)

### 1. Dữ liệu
- **Giá**: nến 1 giờ của BTCUSDT từ API Binance Futures, khoảng 11/2021 – 09/2024.
- **Sentiment lịch sử**: file CSV các tin Bitcoin 2021–2024 kèm điểm sentiment.
- Sentiment được ghép theo giờ; **giờ không có tin thì sentiment giảm dần** theo hệ số 0,9 mỗi giờ từ giá trị trước đó — mô phỏng việc ảnh hưởng của tin tức phai dần.

### 2. Sáu đặc trưng
| Đặc trưng | Ý nghĩa |
|---|---|
| `log_ret` | Log return của nến |
| `volume_log` | Logarit của (1 + khối lượng) — nén khoảng giá trị khối lượng rất rộng |
| `sentiment` | Điểm sentiment đã áp dụng suy giảm |
| `rsi` | RSI 14 kỳ |
| `macd` | Hiệu giữa đường MACD và đường tín hiệu |
| `bb_width` | Độ rộng dải Bollinger (20 kỳ, 2 độ lệch chuẩn) |

Chỉ báo được tính bằng thư viện `ta`.

### 3. Mục tiêu và chia dữ liệu
- Mục tiêu: log return của nến kế tiếp.
- Chia **theo thời gian**: 80% đầu để huấn luyện, 20% cuối để kiểm tra. **Không xáo trộn trước khi chia** — nếu xáo, mô hình được "nhìn thấy tương lai" khi học, kết quả kiểm tra sẽ đẹp giả.

### 4. Kiến trúc và siêu tham số
- LSTM 2 lớp, 64 đơn vị ẩn, dropout 0,2 giữa các lớp.
- Lấy đầu ra ở bước thời gian cuối, qua một lớp tuyến tính ra 1 giá trị.
- Tối ưu Adam, tốc độ học 0,001, hàm mất mát MSE, batch 64, 10 epoch.
- Cắt gradient ở chuẩn 1,0 (tránh gradient bùng nổ — hay gặp với mạng hồi quy).
- Giảm tốc độ học một nửa khi loss không giảm (ReduceLROnPlateau).
- Huấn luyện bằng GPU trên Google Colab.

### 5. Checkpoint
File `.pt` lưu một từ điển gồm: cấu hình mô hình (số chiều, số lớp, dropout), trọng số, danh sách đặc trưng theo đúng thứ tự, kích thước cửa sổ, **tham số của scaler** (tâm và thang của từng đặc trưng), và thông tin thêm như RMSE.

**Vì sao lưu tham số scaler thay vì đối tượng scaler?** Lưu đối tượng scikit-learn dạng pickle sẽ phụ thuộc phiên bản thư viện và cần cài scikit-learn ở service. Lưu hai mảng số thì service chỉ cần tự áp công thức (x − tâm) / thang — đơn giản, không phụ thuộc.

Lưu ý: README mô tả model được phục vụ dạng "TorchScript", nhưng thực tế service nạp checkpoint thường (cấu hình + trọng số) và **dựng lại kiến trúc bằng lớp Python có cùng định nghĩa** với notebook.

---

## Phần C — Phục vụ (prediction-service)

### 1. Bộ đệm giá
Service nghe exchange `tradex.prices` qua queue `prediction.price.queue` và giữ **một bộ đệm cho mỗi cặp (symbol, interval)**, tối đa 100 phần tử. Thông điệp không có interval được gán mặc định `1h`.

### 2. Khi nào dự đoán được
Cần ít nhất **24 + 26 = 50 phần tử** trong bộ đệm: 24 cho cửa sổ và 26 để "làm nóng" MACD (EMA chậm 26 kỳ). Thiếu dữ liệu → trả lỗi 400 kèm số lượng hiện có (thông điệp lỗi ghi "need 24", nhưng ngưỡng thực tế là 50 — một chỗ lệch nhỏ cần sửa).

### 3. Quy trình một lần dự đoán
1. Gọi sentiment-service lấy sentiment mới nhất của symbol (lỗi thì dùng giá trị đã cache, mặc định 0).
2. Tính lại 6 đặc trưng cho từng vị trí trong bộ đệm (bằng numpy thuần, không dùng thư viện `ta`).
3. Lấy 24 dòng cuối, chuẩn hoá bằng tham số scaler trong checkpoint.
4. Chạy mô hình (GPU nếu có, không thì CPU), nhận log return đã chuẩn hoá, chuẩn hoá ngược ra log return thật.
5. Quy ra giá dự đoán và phần trăm thay đổi.
6. Gán tín hiệu:

| Thay đổi dự đoán | Tín hiệu |
|---|---|
| > +1,5% | STRONG_BUY |
| +0,5% đến +1,5% | BUY |
| −0,5% đến +0,5% | HOLD |
| −1,5% đến −0,5% | SELL |
| < −1,5% | STRONG_SELL |

Kết quả kèm giá hiện tại, giá dự đoán, log return, sentiment đã dùng, thông tin mô hình.

### 4. Chế độ "chỉ dự đoán khi được hỏi"
Cờ `auto_predict` mặc định **tắt**: service chỉ dự đoán khi có request (từ giao diện hoặc chat agent), không dự đoán sau mỗi thông điệp giá. Lý do: giá đến liên tục nhiều lần mỗi giây; dự đoán mỗi lần vừa tốn CPU vừa vô nghĩa (kết quả gần như không đổi giữa hai tick).

### 5. Mã tính chỉ báo tách riêng, không phụ thuộc torch
Phần tính đặc trưng nằm trong một module chỉ dùng numpy. Lý do: test được trên CI mà **không cần cài PyTorch** (gói rất nặng). Đây là lý do job CI của prediction-service chỉ cài numpy và pydantic.

### 6. Các endpoint
Dự đoán; trạng thái bộ đệm (mỗi symbol/interval có bao nhiêu, cần bao nhiêu, đã sẵn sàng chưa); thông tin mô hình; danh sách symbol có dữ liệu; cập nhật sentiment thủ công (để thử nghiệm); health/ready/live (ready kiểm tra mô hình đã nạp và RabbitMQ đã kết nối).

---

## Phần D — Đánh giá trung thực

### 1. Harness đánh giá
Một script dựng lại **đúng** tập dữ liệu và cách chia 80/20 của notebook, chạy checkpoint đang triển khai trên tập kiểm tra (4.995 nến 1 giờ, 17/02/2024 – 12/09/2024), và so với các baseline.

**Bước xác minh trước khi tin số liệu**: notebook lưu RMSE kiểm tra 367,95 USD trong checkpoint; harness dựng lại từ đầu và ra đúng 367,95 USD (chênh 0,0000). Nghĩa là harness đánh giá trên đúng những nến mà notebook đã dùng.

### 2. Các baseline
- **Naive (không đổi)**: luôn dự đoán log return = 0.
- **Majority class**: luôn đoán hướng phổ biến hơn trong tập kiểm tra (50,9% số nến tăng → luôn đoán tăng).
- **Persistence**: đoán log return kế tiếp bằng log return vừa xảy ra.

### 3. Kết quả

| Mô hình | RMSE (log return) | MAE (log return) | RMSE (USD) | Đúng hướng |
|---|---|---|---|---|
| Naive | 0,005874 | 0,003809 | 367,44 | không áp dụng |
| Majority class | — | — | — | **50,9%** |
| Persistence | 0,008396 | 0,005631 | 524,26 | 48,0% |
| **LSTM** | 0,005883 | 0,003820 | 367,95 | **49,1%** |
| LSTM với `bb_width` như lúc phục vụ | 0,005884 | 0,003822 | 368,01 | 49,3% |

### 4. Đọc kết quả
- **LSTM đoán đúng hướng 49,1%** — thấp hơn mốc 50,9% của "luôn đoán tăng". Mô hình **không có lợi thế về hướng giá**.
- RMSE của LSTM còn **nhỉnh hơn** dự đoán "không đổi". Thực chất mô hình học cách dự đoán gần 0.
- **Một RMSE thấp dễ gây ảo tưởng**: dự đoán gần 0 thì RMSE tự nhiên thấp. Chỉ số mà tín hiệu BUY/SELL thật sự phụ thuộc là **độ chính xác về hướng**.

### 5. Lỗi lệch huấn luyện – phục vụ (train/serve skew) đã phát hiện
**`bb_width` lệch 100 lần**: lúc huấn luyện, thư viện `ta` trả độ rộng Bollinger dạng **phần trăm** (ví dụ 4,27); lúc phục vụ, code tự viết trả dạng **tỉ lệ** (0,0427). Mô hình nhận một đặc trưng sai thang đo ở production. Đã có unit test ghim cả hai giá trị để không ai vô tình sửa một phía mà quên phía kia. Dòng "LSTM với bb_width như lúc phục vụ" trong bảng cho thấy ảnh hưởng của lỗi này lên kết quả.

### 6. Các lưu ý khác của báo cáo
- **Rò rỉ thống kê**: scaler được fit trên **toàn bộ** chuỗi trước khi chia (như notebook đã làm), nên tập huấn luyện "biết" thang đo của tập kiểm tra. Số liệu được tô đẹp một chút; cần sửa ở lần huấn luyện lại.
- **Lệch một nến**: cửa sổ huấn luyện kết thúc trước nến được dự đoán một bước, trong khi service dựng cửa sổ tới tận nến mới nhất.
- Sentiment trong đánh giá lấy từ CSV tĩnh, nên không nói lên gì về sentiment thật của hệ thống.
- Bỏ qua phí và trượt giá: kể cả đoán đúng hướng hơn baseline cũng chưa chắc có lãi.

### 7. Một điểm cần lưu ý thêm khi đọc mã phục vụ
Collector publish **mọi cập nhật** của nến (kể cả nến đang hình thành, nhiều lần mỗi phút) và mỗi giao dịch cho nến 1 giây. Bộ đệm của prediction-service hiện **thêm mọi thông điệp** vào bộ đệm của interval tương ứng mà không xét cờ "nến đã đóng". Kết quả: bộ đệm `1h` chứa các lát cắt liên tiếp của cùng một vài nến đang hình thành, không phải 50 nến 1 giờ đã đóng như dữ liệu huấn luyện. Đây là một dạng lệch huấn luyện – phục vụ thứ hai. Cách sửa: chỉ đưa vào bộ đệm các thông điệp có cờ nến đã đóng (và có thể khởi tạo bộ đệm bằng nến lịch sử từ Binance REST).

Điều này cũng giải thích một quan sát trong `docs/deployment.md`: sau khoảng 10 phút chạy, bộ đệm của **mọi** khung thời gian, kể cả `1w`, đều báo "đã sẵn sàng" (100/50). Tài liệu đó cho rằng collector đã nạp sẵn lịch sử qua REST, nhưng trong mã hiện tại chương trình chính của collector không gọi hàm lấy lịch sử hay hàm publish lịch sử nào. Bộ đệm đầy nhanh chính vì mỗi khung nhận một cập nhật vài giây một lần — 100 phần tử của bộ đệm `1w` chỉ là vài phút dữ liệu của cùng một nến tuần đang hình thành.

---

## Phần E — Bài học

| Bài học | Biểu hiện |
|---|---|
| So với baseline trước khi tự hào | 49,1% nghe có vẻ "gần một nửa", nhưng luôn đoán tăng đã được 50,9% |
| Chọn đúng chỉ số | RMSE thấp không có nghĩa là có ích; hướng mới quyết định tín hiệu |
| Tái lập trước khi đánh giá | Khớp RMSE 367,95 chứng minh harness đúng |
| Lệch huấn luyện – phục vụ là lỗi im lặng | Không crash, không cảnh báo, chỉ cho kết quả sai — phải chủ động kiểm tra từng đặc trưng |
| Chia theo thời gian, fit scaler chỉ trên tập train | Tránh rò rỉ tương lai |
| Tách phần tính toán thuần khỏi framework nặng | Test được trên CI không cần torch |

**Khuyến nghị đã nêu trong dự án**: sửa `bb_width`, sửa bộ đệm chỉ nhận nến đã đóng, fit lại scaler chỉ trên tập huấn luyện, và **chỉ hiển thị tín hiệu LSTM khi mô hình thắng được baseline**. Cho tới lúc đó, tín hiệu chỉ mang tính minh hoạ.
