# 13 — Chat agent: tool calling và RAG

## 1. Bài toán
Một chatbot hỏi thẳng LLM "BTC hôm nay thế nào?" sẽ trả lời từ **trí nhớ lúc huấn luyện** — cũ hàng tháng, có thể bịa ra tin tức không tồn tại. Phiên bản đầu của dự án đúng là như vậy: route chat của Next.js gọi thẳng Gemini với một prompt ghép sẵn, và LLM không đọc được dự đoán, sentiment hay tin tức thật của hệ thống.

Chat agent giải quyết bằng hai kỹ thuật:
- **Tool calling**: cho LLM khả năng *tự quyết định* gọi công cụ để lấy dữ liệu hiện tại.
- **RAG**: tìm tin tức thật liên quan đến câu hỏi và đưa vào ngữ cảnh để LLM trích dẫn.

---

## 2. Ba công cụ

| Công cụ | Lấy dữ liệu từ đâu | Khi nào dùng |
|---|---|---|
| `get_prediction(symbol, interval?)` | prediction-service | Câu hỏi về hướng giá, dự báo, có nên mua/bán |
| `get_sentiment_summary(symbol, days?)` | sentiment-service (trung bình N ngày, mặc định 7, giới hạn 1–90) | Câu hỏi về tâm lý, cảm xúc thị trường |
| `search_news(query, symbol?, limit?)` | Qdrant, collection `news_chunks` (mặc định 5, tối đa 10 kết quả) | Câu hỏi "đang có chuyện gì", "vì sao giá biến động", cần dẫn tin thật |

Mỗi công cụ gồm hai phần: **mô tả dạng JSON schema** (tên, mô tả, tham số) gửi cho Gemini để nó biết công cụ tồn tại và cách gọi, và **hàm thực thi** chạy khi Gemini yêu cầu.

### 2.1. Nguyên tắc: công cụ không bao giờ ném lỗi
Mọi lỗi (service không phản hồi, mã lỗi HTTP, collection chưa tồn tại) đều được trả về dưới dạng một đối tượng có trường `error`. LLM đọc được và nói "tôi không lấy được dự đoán lúc này" thay vì cả request bị lỗi 500.

**Vì sao?** Một câu trả lời thiếu một phần vẫn tốt hơn không có câu trả lời. Một service phụ thuộc chết không được kéo theo cả tính năng chat.

### 2.2. Làm gọn dữ liệu trước khi đưa cho LLM
- Dự đoán: bỏ mã màu, emoji, thông điệp hiển thị — chỉ giữ giá hiện tại, giá dự đoán, phần trăm, tín hiệu, sentiment đã dùng.
- Sentiment: đổi số trung bình thành **nhãn** "bullish / neutral / bearish" theo cùng ngưỡng ±0,2 dùng trong đánh giá — vì một con số như 0,137 ít ý nghĩa với LLM hơn một nhãn.
- Lỗi lồng nhiều tầng JSON được rút ra thông điệp đọc được.
- Không có dữ liệu sentiment (404) **không bị coi là lỗi**, chỉ trả "0 mẫu" kèm ghi chú.

Lý do: ít token hơn → rẻ hơn, nhanh hơn, và LLM ít bị nhiễu.

### 2.3. Chuẩn hoá symbol
LLM có thể viết `BTC`, `btc/usdt`, `BTC-USD`. Mọi biến thể được chuẩn hoá về `BTCUSDT` trước khi gọi service.

---

## 3. Vòng lặp agent

1. Gửi câu hỏi của người dùng cho Gemini, kèm **system prompt** và danh sách công cụ.
2. Nếu Gemini trả về yêu cầu gọi công cụ → chạy các công cụ đó → gửi kết quả lại cho Gemini.
3. Lặp lại tối đa **3 vòng**.
4. Khi Gemini trả về văn bản → đó là câu trả lời cuối.
5. Nếu hết 3 vòng mà Gemini vẫn đòi công cụ → gửi thêm một tin "trả lời ngay bằng kết quả đã có, không gọi thêm công cụ" để buộc kết thúc bằng văn bản.

### Các quyết định thiết kế
- **Giới hạn 3 vòng**: một mô hình "bối rối" có thể gọi công cụ mãi; giới hạn đảm bảo request luôn kết thúc và chi phí có trần.
- **Các công cụ trong cùng một vòng chạy song song**: ba lời gọi HTTP tuần tự là khác biệt giữa câu trả lời nhanh và câu trả lời ì ạch.
- **Tắt chế độ tự động gọi hàm của SDK**: vòng lặp tự viết để kiểm soát số vòng, chạy song song và ghi lại từng bước.
- **Không dùng framework agent**: toàn bộ luồng điều khiển chỉ vài chục dòng, nhìn thấy và test được.

### System prompt nói gì
- Bạn là trợ lý giao dịch crypto của nền tảng; dùng công cụ thay vì trí nhớ vì dữ liệu huấn luyện đã cũ.
- Gợi ý công cụ nào cho loại câu hỏi nào; được gọi nhiều công cụ cùng lúc.
- Khi dẫn tiêu đề tin, **dùng nguyên văn** tiêu đề do `search_news` trả về, không bao giờ tự bịa.
- Mọi nhận định phải dựa trên kết quả công cụ; công cụ lỗi thì nói rõ.
- Ngắn gọn (2–4 đoạn, dưới 150 từ), nêu cả góc tăng và giảm khi mơ hồ, kết thúc bằng lưu ý không phải lời khuyên tài chính.
- Ngữ cảnh hiện tại: symbol đang xem và giá hiện tại (lấy từ giao diện).

---

## 4. RAG: tìm tin theo nghĩa

### 4.1. Nạp tin vào Qdrant
Script nạp đọc các bài trong `collected_news` (do sentiment-service thu thập — **không có nguồn dữ liệu mới**), gán symbol theo từ khoá hoặc mã Yahoo, tạo embedding, ghi vào Qdrant. Chi tiết về tính idempotent, ID tất định và dấu vân tay nội dung ở file 10.

### 4.2. Khi tìm kiếm
1. Tạo embedding cho câu hỏi (với Gemini có phân biệt loại tác vụ "truy vấn" và "tài liệu").
2. Tìm các vector gần nhất trong Qdrant, lọc theo symbol nếu có.
3. Trả về tiêu đề, link, symbol, thời điểm đăng, 300 ký tự tóm tắt và điểm liên quan.

### 4.3. Hai mô hình embedding
| | Gemini `gemini-embedding-001` | Cục bộ `all-MiniLM-L6-v2` |
|---|---|---|
| Số chiều | 3.072 | 384 |
| Cần khoá API | Có | Không |
| Chạy ở đâu | Cloud | CPU trong service |

Hai loại không dùng chung collection (khác số chiều). Có tuỳ chọn cho phép rơi về mô hình cục bộ khi Gemini không dùng được.

### 4.4. Hai bug hiệu năng đáng nhớ
- **Tạo embedding đồng bộ trong hàm async → 25 giây**: lần gọi đầu nạp mô hình embedding và tính toán ngay trên vòng lặp sự kiện, chặn mọi công cụ khác trong cùng vòng. Chuyển phần tính toán sang luồng phụ → **52 mili-giây**. Bài học: một lời gọi CPU đồng bộ trong code async chặn *mọi* request khác, không chỉ request của nó.
- **Health check tự tạo client Qdrant thứ hai**: ở chế độ nhúng, Qdrant khoá thư mục dữ liệu; client thứ hai đụng khoá của client đầu nên health báo lỗi giả. Bài học: health check chỉ **quan sát**, không **cấp phát** tài nguyên. Bộ embedding và client Qdrant được tạo **một lần mỗi tiến trình** và dùng lại.

---

## 5. Backend dự phòng: planner theo luật (`AGENT_BACKEND=rules`)

Khi không có khoá Gemini, hoặc Gemini lỗi giữa chừng, agent chuyển sang một **planner tất định**:
- Câu hỏi chứa từ về dự báo/mua bán (predict, price, buy, sell, should i, good time…) → gọi `get_prediction`.
- Câu hỏi chứa từ về tâm lý (sentiment, mood, fear, greed, panic…) → gọi `get_sentiment_summary`.
- **Luôn** gọi `search_news` — vì đây là công cụ neo câu trả lời vào dữ liệu thật, không có câu hỏi thị trường nào mà tin thật lại vô ích.
- Các công cụ chạy song song, kết quả được ghép vào một mẫu câu trả lời.
- Câu trả lời **nói rõ** rằng nó được tạo không có LLM: "số liệu là thật, câu chữ là mẫu".

**Vì sao cần?**
- Tính năng vẫn dùng được khi không có LLM.
- Planner đi qua **đúng cùng đường thực thi** với Gemini (gọi công cụ, ghi trace, stream SSE), nên test được toàn bộ "đường ống" mà không cần gọi mạng.
- Trung thực với người dùng: không giả vờ có AI khi không có.

Khi Gemini lỗi, các lời gọi công cụ đã chạy được giữ lại trong trace, và lỗi được ghi kèm.

---

## 6. Streaming SSE và trace

### 6.1. Định dạng
- Các mẩu văn bản: mỗi sự kiện chứa một trường `text`.
- Ngay trước khi kết thúc: một sự kiện `trace`.
- Kết thúc: `[DONE]`.

Định dạng này **giữ nguyên như phiên bản cũ**, nên bảng chat ở frontend không phải sửa — client cũ bỏ qua sự kiện không có trường `text`, nên sự kiện trace là bổ sung an toàn.

### 6.2. Cách stream thực tế
Agent tạo xong **toàn bộ** câu trả lời rồi mới cắt theo từ (giữ nguyên khoảng trắng để ghép lại chính xác) và gửi từng mẩu, cách nhau 12 mili-giây. Đây không phải streaming từng token từ LLM mà là "streaming trình bày": đơn giản hơn nhiều khi có vòng gọi công cụ (không biết trước vòng nào là vòng cuối), và trải nghiệm người dùng vẫn giống chữ đang chạy ra.

Nếu xảy ra lỗi ngoài dự kiến, stream vẫn **luôn kết thúc** bằng một thông điệp lỗi thân thiện và `[DONE]` — trình duyệt không bị treo chờ.

### 6.3. Trace
Mỗi lượt ghi lại: backend nào đã trả lời, bao nhiêu vòng, từng công cụ đã gọi với tham số gì, mất bao lâu, thành công hay lỗi, và lỗi tổng nếu có. Câu hỏi "nó có thực sự tìm tin không?" được trả lời bằng log, không phải bằng cách tin vào câu văn.

---

## 7. Đường đi của một câu hỏi
1. Người dùng gõ câu hỏi trong bảng chat, kèm symbol đang xem và giá hiện tại.
2. Trình duyệt gửi tới `/api/chatbot` (cùng tên miền).
3. Nginx chuyển route này về Next.js.
4. Route của Next.js kiểm tra có câu hỏi và symbol, rồi chuyển tiếp tới `chat-agent-service` với timeout 60 giây (agent có thể gọi nhiều công cụ). Stream được chuyển thẳng về trình duyệt; timeout chỉ được huỷ khi stream **kết thúc**, không phải khi nhận header — tránh cắt câu trả lời dài giữa chừng.
5. Agent chạy vòng lặp, stream câu trả lời và trace.

**Vì sao đi qua Next.js thay vì gọi thẳng chat-agent-service?** Giữ cùng tên miền (không phải cấu hình CORS), giấu địa chỉ service nội bộ, và giữ nguyên hợp đồng API cũ mà frontend đang dùng.

---

## 8. Giới hạn trung thực
- **Vòng gọi Gemini thật chưa từng chạy end-to-end** vì khoá Gemini bị khoá trong giai đoạn phát triển phần này. Những gì đã chạy thật: các công cụ, truy xuất Qdrant, trace, streaming (qua planner theo luật), và bộ test.
- Route chat hiện **không yêu cầu đăng nhập**.
- Chất lượng câu trả lời phụ thuộc chất lượng dự đoán và sentiment — vốn chưa thắng baseline (file 11, 12).

## 9. Kiểm thử
Bộ test của service (khoảng 46 hàm test, một số được tham số hoá) dùng Qdrant chế độ nhúng và bộ embedding giả: kiểm tra planner chọn đúng công cụ, công cụ trả lỗi thay vì ném ngoại lệ, định dạng SSE, trace, nạp dữ liệu idempotent, phát hiện lệch số chiều vector. Chạy trên CI không cần container hay khoá API.
