# 11 — Phân tích sentiment tin tức

## 1. Mục tiêu
Biến tin tức thô thành một tín hiệu định lượng mà hệ thống dùng được:
- **Điểm sentiment** từ −1 (rất tiêu cực) đến +1 (rất tích cực);
- **Cảm xúc chủ đạo**: Optimism (lạc quan), Greed (tham lam), Excitement (hào hứng), Fear (sợ hãi), Anger (giận dữ), Pessimism (bi quan);
- **Symbol bị ảnh hưởng**, ví dụ ETHUSDT;
- **Lý giải** ngắn bằng văn bản.

Tín hiệu này được dùng ở bốn nơi: bảng sentiment trên giao diện, đặc trưng đầu vào của mô hình LSTM, công cụ của chat agent, và nguồn sinh cảnh báo.

---

## 2. Pipeline từ đầu đến cuối

### Bước 1 — Thu thập theo lịch
Một bộ lập lịch chạy nền trong sentiment-service, khởi động 10 giây sau khi service lên, rồi **cứ 5 phút** chạy một lần:
- **Yahoo Finance**: tin theo các mã BTC-USD, ETH-USD, BNB-USD, SOL-USD, XRP-USD, tối đa 10 tin mỗi nguồn mỗi lượt.
- **Reddit**: các subreddit cryptocurrency, bitcoin, ethereum, CryptoMarkets — **chỉ khi** có cấu hình client id/secret; không có thì bỏ qua, không lỗi.

Tin được lưu vào `collected_news`. **Chống trùng** bằng id gốc của bài ở nguồn: bài đã có thì không lưu lại.

Ngoài lịch tự động, có các endpoint để kích hoạt thu thập thủ công và phân tích các tin còn tồn.

### Bước 2 — Phân tích ngay sau khi thu
Với các tin mới chưa phân tích, service lấy mã của nguồn (ví dụ Yahoo `BTC-USD`) làm **gợi ý symbol**, chuyển về dạng `BTCUSDT`, rồi gọi bộ phân tích.

### Bước 3 — Chọn backend phân tích
Thứ tự quyết định:
1. Nếu bật cờ dùng mock → dùng bộ chấm theo từ khoá.
2. Nếu cấu hình `SENTIMENT_BACKEND=local` → dùng mô hình cục bộ; nếu mô hình cục bộ lỗi → rơi xuống bước 3.
3. Nếu không có khoá Gemini → dùng bộ chấm theo từ khoá.
4. Gọi Gemini; nếu Gemini lỗi (mạng, khoá bị khoá, trả về không phải JSON) → dùng bộ chấm theo từ khoá.

Nguyên tắc: **chuyển backend chỉ có thể làm chất lượng giảm, không bao giờ làm pipeline ngừng chạy.**

### Bước 4 — Lưu và đánh dấu
Kết quả lưu vào `sentiments`, kèm trường `backend` cho biết ai đã tạo ra nó. Tin gốc được đánh dấu đã phân tích và gắn id kết quả.

### Bước 5 — Phát sự kiện
- Mỗi kết quả: publish `sentiment.result.<SYMBOL>` → WebSocket gateway đẩy xuống người đang xem coin đó.
- Nếu |điểm| ≥ 0,8 (ngưỡng cấu hình được): publish thêm `sentiment.alert.<SYMBOL>.<loại>` → kích hoạt luồng cảnh báo (file 14).
- Hết một lượt thu thập: publish `sentiment.batch.complete` kèm tổng số bài, các symbol và điểm trung bình.

---

## 3. Ba backend phân tích

### 3.1. Gemini (mặc định)
Prompt yêu cầu Gemini đóng vai chuyên gia phân tích tài chính và:
- xác định cặp giao dịch chính của bài (không rõ thì dùng `CRYPTO`);
- cho điểm theo một **thang hiệu chỉnh** mô tả rõ từng khoảng (+0,8 đến +1: cực kỳ tích cực; −0,2 đến +0,2: trung tính; …);
- chọn một trong sáu cảm xúc, có định nghĩa từng cảm xúc;
- viết lý giải 150–250 từ bao gồm: chất xúc tác chính, tác động ngắn hạn và trung hạn, các bên liên quan, rủi ro/góc nhìn ngược, độ tin cậy nguồn;
- **chỉ trả về JSON**.

Nếu bài được thu từ luồng của một mã cụ thể, prompt được bổ sung "symbol nguồn" để Gemini ưu tiên mã đó trừ khi bài rõ ràng nói về coin khác.

Phân tích kết quả: bỏ khung markdown nếu có, parse JSON, ép điểm vào khoảng [−1, 1], cảm xúc lạ thì mặc định Optimism, cắt lý giải tối đa 1.500 ký tự.

Tên model đọc từ biến `GEMINI_MODEL` — vì Google đã gỡ nhiều tên model mà dự án từng dùng; đổi model chỉ cần sửa biến môi trường.

### 3.2. Mô hình cục bộ (`SENTIMENT_BACKEND=local`)
Chạy trên CPU, không cần khoá API, không tốn phí. Có hai biến thể chọn bằng `LOCAL_MODEL_VARIANT`:

| Biến thể | Là gì | Đầu ra |
|---|---|---|
| `base` | Checkpoint công khai `distilroberta-finetuned-financial-news-sentiment-analysis`, **không huấn luyện thêm** | Ba lớp tiêu cực/trung tính/tích cực, quy ra điểm −0,7 / 0 / +0,7; cảm xúc được **suy ra tất định từ điểm** |
| `student` | Checkpoint trên + LoRA adapter tự huấn luyện, hai "đầu" ra | Điểm liên tục (qua hàm tanh để nằm trong [−1, 1]) và một trong sáu cảm xúc |

Đặc điểm kỹ thuật:
- Nạp mô hình **lười và có cache**: lần gọi đầu nạp, các lần sau dùng lại; có tuỳ chọn nạp sẵn lúc khởi động.
- Suy luận là việc CPU đồng bộ nên được đẩy sang **luồng phụ** để không chặn vòng lặp sự kiện của FastAPI.
- Thư viện ML được **import lười**: service vẫn khởi động được khi không cài torch (ảnh Docker mặc định không cài phần ML để nhẹ).
- Lý giải của backend cục bộ ghi rõ: "chấm điểm cục bộ, không sinh lý giải" — **không giả vờ** đã phân tích như một con người.

Lưu ý cấu hình: trong code, giá trị mặc định của biến thể là `student`, nhưng Compose đặt mặc định là `base` — đúng với kết quả đánh giá bên dưới.

### 3.3. Bộ chấm theo từ khoá (mock)
- Đếm các từ tích cực (surge, rally, bullish, adoption…) và tiêu cực (crash, dump, ban, fraud…).
- Điểm = (số tích cực − số tiêu cực) / tổng, cộng thêm một chút ngẫu nhiên; không có từ nào thì ngẫu nhiên quanh 0.
- Cảm xúc chọn theo khoảng điểm (có ngẫu nhiên giữa các cảm xúc cùng nhóm).
- Lý giải là một đoạn văn mẫu chọn ngẫu nhiên theo cảm xúc.

**Cần hiểu rõ**: kết quả mock trông giống phân tích thật (có cả đoạn lý giải dài), nhưng chỉ là heuristic + ngẫu nhiên. Đây chính là lý do phải có trường `backend`: không có nó, không phân biệt được mock và Gemini khi nhìn dữ liệu. Endpoint `/health` cũng báo backend **thực sự** đang trả lời (ví dụ "cấu hình gemini nhưng thực tế mock vì không có khoá").

---

## 4. Thí nghiệm: chưng cất (distillation) bằng LoRA

### 4.1. Ý tưởng
Gọi Gemini cho mỗi bài tốn tiền và chậm. Ý tưởng: lấy các nhãn mà Gemini đã gán trong pipeline thật làm "đáp án của thầy", huấn luyện một mô hình nhỏ chạy cục bộ ("trò") bắt chước. Nếu thành công: chất lượng gần Gemini, chi phí bằng 0, nhanh hơn nhiều.

### 4.2. Cách làm
- **Mô hình nền**: DistilRoBERTa đã fine-tune cho tin tài chính (~82 triệu tham số).
- **LoRA**: hạng (rank) 16, alpha 32, áp vào các ma trận `query` và `value` của attention. Chỉ ~300 nghìn tham số được huấn luyện (khoảng 0,36% tổng).
- **Hai đầu ra huấn luyện đồng thời**: đầu hồi quy cho điểm (hàm mất mát MSE) và đầu phân loại cho cảm xúc (CrossEntropy).
- **Gộp vector câu bằng trung bình các token** (mean pooling) thay vì dùng token đặc biệt đầu câu — với vài trăm tiêu đề ngắn, không đủ dữ liệu để chỉnh lại lớp pooler, trung bình cho vector ổn định hơn.
- Dữ liệu: 140 dòng train, 36 dòng validation, xuất từ các bản ghi trong `sentiments`.
- Kiến trúc mô hình trò được định nghĩa ở **một chỗ duy nhất** (module mô hình cục bộ của service), script huấn luyện import từ đó — để adapter đã lưu không bao giờ bị nạp vào một lớp đã bị sửa khác đi.

### 4.3. Đánh giá
Ba hệ thống cùng chấm **50 bài có nhãn tham chiếu**, gom điểm về ba nhóm (tăng / trung tính / giảm) với cùng ngưỡng (±0,2). 50 bài này không trùng với bất kỳ dòng train/validation nào.

| | `base` (không huấn luyện) | `student` (LoRA) | Đường pipeline (API) |
|---|---|---|---|
| Độ chính xác theo nhóm | **66,0%** | 58,0% | 56,0% |
| Độ chính xác cảm xúc | không áp dụng (3 lớp) | 28,0% | 24,0% |
| Độ trễ trung bình / bài | ~41 ms | 41 ms | 229 ms |
| Chi phí biên | 0 | 0 | ~1.350 token đầu vào / bài |

Mốc so sánh tối thiểu (luôn đoán nhóm phổ biến nhất): 36,0%.

### 4.4. Kết luận — một kết quả âm tính trung thực
- **LoRA làm mô hình tệ đi 8 điểm** so với chính checkpoint ban đầu. Huấn luyện đã phá hỏng một mô hình đang hoạt động tốt.
- **Nguyên nhân nằm ở nhãn, không nằm ở phương pháp.** Khoá Gemini bị khoá *trước khi* xuất dữ liệu huấn luyện, nên 176 dòng dữ liệu mang nhãn từ **bộ chấm theo từ khoá** chứ không phải từ Gemini. Mô hình trò đã học bắt chước một biểu thức chính quy có thêm nhiễu ngẫu nhiên.
- Cột "pipeline" cũng là bộ chấm từ khoá (0/50 bài tới được Gemini), nên bảng trên thực chất là **so với heuristic**, không phải so với Gemini.
- Mô hình trò **gần như không nhận ra tin trung tính**: chỉ bắt được 1/16 bài trung tính (recall 6,2%), đẩy phần còn lại sang tăng hoặc giảm. Với ứng dụng giao dịch, một mô hình không bao giờ nói "không có tín hiệu rõ" sẽ bơm nhiễu vào tín hiệu mua/bán phía sau.
- Độ bám theo "thầy" trên tập validation rất thấp (tương quan Spearman 0,172) — xác nhận nhãn thầy mang nhiều nhiễu.

**Phát hiện thực sự có giá trị**: checkpoint công khai *chưa huấn luyện* thắng đường API trả phí (66% so với 56%), nhanh hơn khoảng 5,6 lần và miễn phí. Vì vậy biến thể `base` là lựa chọn cục bộ được khuyến nghị, và chưa biến thể cục bộ nào được bật mặc định ở production.

### 4.5. Lưu ý khi trích dẫn số liệu
- 50 nhãn tham chiếu được **LLM soạn nháp và chờ người duyệt** (ghi trong báo cáo là `llm_draft`), nên đây là tỉ lệ đồng thuận với một tham chiếu nháp, chưa phải ground truth đã kiểm chứng.
- 50 bài là tập nhỏ: lật một bài là đổi 2 điểm phần trăm; chênh lệch dưới ~5 điểm nên coi là nhiễu.
- Nội dung bài là tóm tắt Yahoo (~150 ký tự), không phải toàn văn.
- Độ trễ của đường pipeline bao gồm một lần gọi Gemini thất bại trước khi rơi xuống mock.

### 4.6. Phát hiện về chi phí
Prompt mẫu chiếm khoảng **1.289 token**, trong khi một bài trung bình chỉ ~61 token. Tức là **95,5% chi phí mỗi lần gọi là để gửi lại cùng một đoạn hướng dẫn**. Cách tiết kiệm rẻ nhất: rút gọn prompt hoặc dùng prompt caching của nhà cung cấp — độc lập với việc có mô hình cục bộ hay không.

### 4.7. Bước tiếp theo đã chuẩn bị sẵn
Mọi script đã sẵn sàng: khôi phục khoá Gemini → phân tích lại backlog để có nhãn thật → xuất dữ liệu → huấn luyện → đánh giá lại. Mốc phải vượt là 66,0% của checkpoint chưa huấn luyện. Ngoài ra nên thêm trọng số lớp hoặc nới rộng vùng trung tính để mô hình biết nói "trung tính".

---

## 5. Bài học rút ra

| Bài học | Biểu hiện trong dự án |
|---|---|
| Fallback âm thầm che giấu sự cố | Khoá chết nhưng dữ liệu vẫn "đẹp" → thêm trường `backend` và báo backend thực trong `/health` |
| Luôn có nhóm đối chứng | So `student` với `base` chưa huấn luyện mới thấy huấn luyện đã làm hại |
| Chất lượng nhãn quyết định chất lượng distillation | Trò học theo regex thì giỏi lắm cũng chỉ bằng regex |
| Độ chính xác tổng có thể che giấu điểm yếu | Ma trận nhầm lẫn mới cho thấy không nhận ra trung tính |
| Đo chi phí trước khi tối ưu | Phát hiện 95% token là prompt mẫu |
| Không commit khoá API | Khoá bị Google khoá vì nằm trong repo public, chặn cả loạt công việc phía sau |
