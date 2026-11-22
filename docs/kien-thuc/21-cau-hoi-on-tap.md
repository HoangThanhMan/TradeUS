# 21 — Câu hỏi ôn tập

Câu hỏi được chia theo cấp độ. Mỗi câu có gợi ý trả lời ngắn và file để đọc lại. Nên tự trả lời trước khi xem gợi ý.

---

## Cấp 1 — Cơ bản

**1. TradeUS làm gì, và không làm gì?**
> Nền tảng phân tích crypto realtime: biểu đồ, sentiment tin tức, dự đoán LSTM, chat agent, backtest, cảnh báo. Không đặt lệnh thật, chưa phục vụ người dùng thật, mô hình ML chưa thắng baseline. (01)

**2. Một cây nến gồm những thông tin gì? Nến "đang hình thành" khác nến "đã đóng" thế nào?**
> OHLCV. Nến đang hình thành còn thay đổi giá đóng/cao/thấp; nến đã đóng thì cố định. (02)

**3. Vì sao giá realtime dùng WebSocket còn đăng nhập dùng REST?**
> Giá cần server chủ động đẩy liên tục và client gửi lệnh đăng ký; đăng nhập là một câu hỏi – một câu trả lời. (02)

**4. Vì sao chat dùng SSE mà không dùng WebSocket?**
> Chỉ cần một chiều server → client cho một câu trả lời chảy ra dần; SSE đơn giản hơn, đi qua proxy dễ. (02, 13)

**5. Ba vai trò người dùng là gì?**
> user, vip, admin. (06)

**6. Kể tên 5 thành phần hạ tầng và vai trò của từng cái.**
> RabbitMQ (truyền sự kiện), MongoDB (dữ liệu chính), Redis (cooldown), Qdrant (tìm tin theo nghĩa), Nginx (cửa vào, cân bằng tải). (03)

**7. Mật khẩu được lưu thế nào?**
> Băm bằng bcrypt 10 vòng, không bao giờ lưu dạng gốc, không bao giờ trả về trong API. (06)

---

## Cấp 2 — Trung cấp

**8. Kể ba luồng dữ liệu chính của hệ thống.**
> Stream giá (Binance → collector → RabbitMQ → ws-gateway → trình duyệt); REST (trình duyệt → Nginx → api-gateway → service); chat (trình duyệt → Next.js → chat-agent → công cụ, stream SSE về). (03)

**9. Vì sao dùng RabbitMQ cho giá thay vì collector gọi HTTP tới từng gateway?**
> Một nguồn – nhiều nơi nhận; collector không cần biết ai nghe; thêm bên nhận chỉ cần thêm queue; bên nhận chết/chậm không ảnh hưởng collector. (03, 04)

**10. Vì sao mỗi ws-gateway có queue riêng? Nếu dùng chung một queue thì sao?**
> Để cả hai nhận mọi thông điệp (fan-out). Dùng chung thì RabbitMQ chia luân phiên, mỗi cập nhật chỉ tới một gateway, một nửa người dùng không thấy. (03, 09)

**11. Vì sao Nginx dùng `ip_hash`? Cái giá là gì?**
> Gateway giữ đăng ký của client trong RAM nên client phải luôn về cùng gateway. Cái giá: chia theo IP không theo tải (NAT dồn một gateway), gateway chết thì mất đăng ký. (08)

**12. Access token và refresh token khác nhau thế nào? Vì sao cần cả hai?**
> 15 phút vs 7 ngày; access chứa userId/email/role, refresh chỉ userId. Access ngắn để giảm thiệt hại khi lộ; refresh dài để không phải đăng nhập lại liên tục. (06)

**13. Vì sao guard của gateway "mặc định đóng"?**
> Quên khai báo thì route bị chặn (lỗi an toàn) thay vì bị lộ. Route công khai phải gắn `@Public()`. (06)

**14. Vừa được duyệt VIP nhưng giao diện vẫn coi là user thường — vì sao?**
> Vai trò nằm trong access token đã cấp; cần refresh hoặc đăng nhập lại để có token mới mang vai trò mới. (06)

**15. Vì sao queue email bền và có ack, còn queue giá của gateway không bền, không ack?**
> Yêu cầu gửi mail không được mất; giá cũ vô giá trị, ưu tiên tốc độ. (09)

**16. TTL 60 giây trên queue giá của prediction-service để làm gì?**
> Khi service dừng lâu rồi chạy lại, không phải xử lý một núi giá cũ làm lệch bộ đệm. (09)

**17. Redis giải quyết cooldown thế nào, và vì sao không lưu trong RAM của service?**
> Khoá có TTL; còn khoá là còn cooldown. RAM sẽ mất khi restart và không chia sẻ giữa nhiều bản sao. (10, 14)

**18. Vì sao mỗi service một database logic?**
> Database per service: đổi schema không phá service khác; muốn dữ liệu của service khác phải qua API. (10)

---

## Cấp 3 — Nâng cao

**19. Vì sao dự đoán log return thay vì giá?**
> Giá không dừng, phân phối đổi theo thời gian; log return dao động quanh 0, ổn định hơn và quy ngược ra giá dễ. (12)

**20. Vì sao phải chia train/test theo thời gian?**
> Xáo trộn thì mô hình "thấy tương lai" khi học, kết quả kiểm tra đẹp giả. (12)

**21. LSTM đoán đúng hướng 49,1%. Đó là tốt hay xấu?**
> Xấu: luôn đoán tăng đã được 50,9%. RMSE cũng không tốt hơn dự đoán "không đổi". Mô hình không có lợi thế. (12)

**22. Train/serve skew là gì? Kể hai ví dụ trong dự án.**
> Đặc trưng khác nhau giữa huấn luyện và phục vụ. Ví dụ: `bb_width` lệch 100 lần (phần trăm vs tỉ lệ); bộ đệm phục vụ nhận tick của nến đang hình thành trong khi huấn luyện dùng nến đã đóng. (12)

**23. Vì sao harness đánh giá phải tái lập RMSE 367,95 trước khi so sánh?**
> Để chứng minh đánh giá trên đúng dữ liệu và cách chia của notebook; nếu không khớp thì mọi so sánh đều đáng ngờ. (12, 17)

**24. Vì sao LoRA distillation làm mô hình tệ hơn checkpoint gốc 8 điểm?**
> Nhãn huấn luyện đến từ bộ chấm từ khoá (khoá Gemini bị khoá), mô hình trò học bắt chước regex có nhiễu. Lỗi ở nhãn, không ở phương pháp. (11)

**25. Vì sao cần so mô hình trò với checkpoint *chưa huấn luyện*?**
> Đó là nhóm đối chứng: không có nó thì không biết huấn luyện đã giúp hay hại. (11)

**26. Vì sao trường `backend` trên mỗi bản ghi sentiment lại quan trọng?**
> Fallback sang mock trông như kết quả thật; trường này làm việc fallback nhìn thấy và đếm được. (10, 11)

**27. Vì sao các công cụ của agent "không bao giờ ném lỗi"?**
> Lỗi trả về dạng dữ liệu để LLM báo lại; câu trả lời xuống cấp thay vì cả request lỗi 500. (13)

**28. Vì sao giới hạn 3 vòng gọi công cụ, và vì sao chạy song song trong một vòng?**
> Giới hạn để luôn kết thúc và có trần chi phí; song song để giảm độ trễ khi gọi nhiều service. (13)

**29. Planner theo luật có ích gì ngoài việc làm dự phòng?**
> Đi cùng đường thực thi với Gemini nên test được toàn bộ đường ống (công cụ, trace, SSE) không cần mạng; trung thực vì nói rõ không có LLM. (13)

**30. Bug "tìm tin mất 25 giây" dạy điều gì?**
> Lời gọi CPU đồng bộ trong code async chặn mọi request khác; phải đẩy sang luồng phụ (52 ms sau khi sửa). (13, 17)

**31. Vì sao hai mô hình embedding không dùng chung một collection Qdrant?**
> Khác số chiều (3.072 vs 384); trộn vào sẽ cho kết quả vô nghĩa. Code kiểm tra số chiều và báo lỗi ngay. (10, 13)

---

## Cấp 4 — Chuyên sâu / thiết kế

**32. Làm sao biến ws-gateway thành stateless? Lợi ích là gì?**
> Đưa đăng ký vào Redis và dùng Socket.IO Redis adapter. Khi đó dùng được mọi chiến lược cân bằng tải, gateway chết không mất đăng ký, bỏ được `ip_hash`. (08, 19)

**33. Health check của collector nên đo gì?**
> Tiến triển: thời gian từ thông điệp cuối được publish; quá ngưỡng thì báo không khoẻ. Đo "socket còn mở" không bắt được trường hợp ngừng publish. (08, 17)

**34. Mô hình tin cậy giữa các service có rủi ro gì, sửa thế nào?**
> Endpoint nội bộ không xác thực, kể cả trả hash mật khẩu; ai vào được mạng nội bộ đều gọi được. Sửa bằng xác thực service-to-service hoặc network policy. (06, 19)

**35. Kể ba chỗ phân quyền hiện chỉ dựa vào client hoặc thiếu kiểm tra.**
> VIP-only chỉ ở giao diện; `user_id` của subscription lấy từ client; route chat không yêu cầu đăng nhập. (06, 15, 19)

**36. Cooldown hiện có race condition nào? Sửa ra sao?**
> Kiểm tra rồi mới ghi khoá là hai bước; hai cảnh báo đồng thời đều gửi. Dùng một lệnh "đặt nếu chưa có kèm TTL". (10, 14)

**37. Tuỳ chọn "AI prediction" trong backtest thực chất là gì? Nên xử lý thế nào?**
> Hàm chấm điểm theo luật (RSI, SMA, Bollinger, khối lượng) cộng nhiễu ngẫu nhiên, kèm thời gian chờ giả lập — không phải LSTM. Nên ghi rõ là heuristic hoặc thay bằng lời gọi prediction-service thật. (15, 19)

**38. Vì sao Caddy chỉ lo TLS còn Nginx lo định tuyến?**
> Nginx chọn location theo tiền tố dài nhất; Caddy không sắp các proxy cùng loại theo độ cụ thể, dễ để route "bắt tất cả" nuốt `/api`. Giữ định tuyến một nơi là ít rủi ro nhất. (16)

**39. Nếu phải chọn 3 việc để làm trước khi đưa hệ thống lên công khai, bạn chọn gì và vì sao?**
> Gợi ý: (1) bảo vệ endpoint nội bộ và sửa phân quyền (subscription, VIP, chat) — rủi ro bảo mật cao, sửa rẻ; (2) thu hồi bí mật đã lộ và bật quét bí mật trong CI; (3) thêm metrics/alerting và health theo tiến triển — không biết hệ thống chết thì không vận hành được. (19)

**40. Kể một kết quả âm tính trong dự án và vì sao nó có giá trị.**
> Ví dụ: checkpoint sentiment chưa huấn luyện (66%) thắng cả mô hình tự fine-tune (58%) lẫn đường API (56%). Nó chỉ ra lựa chọn rẻ hơn mà tốt hơn, và phát hiện vấn đề nguồn nhãn — điều chỉ thấy được nhờ có nhóm đối chứng. (11)
