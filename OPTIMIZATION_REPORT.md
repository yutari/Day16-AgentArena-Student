# BÁO CÁO GIẢI PHÁP TỐI ƯU HÓA CITATION VÀ EFFICIENCY

Tài liệu này trình bày chi tiết về giải pháp cải tiến hệ thống Agent Arena nhằm tối ưu hóa độ chính xác thông tin (Grounding) đối với các trường hợp có văn bản mâu thuẫn (như `pub-04-lam-viec-tu-xa`) nhưng vẫn bảo toàn hiệu năng tài nguyên (Efficiency) cho các trường hợp thông thường khác.

---

## 1. Đặt vấn đề & Thách thức ban đầu

Trong các phiên bản trước, hệ thống gặp khó khăn khi xử lý các brief có chứa nguồn tài liệu mâu thuẫn hoặc có nhiều phiên bản (ví dụ: Quy chế làm việc từ xa của toàn công ty vs. Quy chế riêng của Phòng Kỹ thuật). 

* **Vấn đề Grounding:** Agent chỉ đọc một tài liệu đầu tiên và đưa ra kết luận (chỉ đạt Grounding 27.5/55).
* **Giải pháp ban đầu:** Thêm chỉ thị vào System Prompt buộc Agent phải đọc ít nhất hai tài liệu cùng chủ đề khi phát hiện nguồn trùng tiêu đề.
* **Hệ quả (Trade-off):** 
  - Giải quyết được bài toán mâu thuẫn của `pub-04` (Grounding tăng lên 55/55).
  - Tuy nhiên, điều kiện kích hoạt quá rộng khiến các brief thông thường (không có mâu thuẫn thực sự) cũng bị kích hoạt quá trình đọc thêm tài liệu phụ.
  - Làm tăng số lượng **Model Calls**, **Tool Calls** và **Tokens**, khiến điểm Efficiency của 5 brief khác giảm mạnh (gây sụt giảm trung bình từ 4 - 6 điểm mỗi brief).

---

## 2. Giải pháp cải tiến tối ưu hóa (Optimization Solution)

Để giải quyết bài toán trade-off trên, chúng tôi đã triển khai các cải tiến cốt lõi dưới đây nhằm nâng cao độ chính xác của bộ phát hiện nguồn mâu thuẫn (Contradiction Detector) và kiểm soát chi phí thực thi:

### 2.1. Thu hẹp phạm vi quét của bộ phát hiện (Detector Range)
* Thay vì quét qua top 4 kết quả tìm kiếm đầu tiên của công cụ `search` để tìm tài liệu trùng tên, hệ thống rút gọn phạm vi xuống **top 2 kết quả đầu tiên**. Điều này giúp hạn chế việc phát hiện nhầm các tài liệu ít liên quan ở trang sau.

### 2.2. Nhận dạng mâu thuẫn thực tế dựa trên ngữ nghĩa (Semantic Contradiction)
* Hệ thống không chỉ dựa vào việc trùng lặp tiền tố tiêu đề (stem title) để kích hoạt tải thêm tài liệu.
* Chỉ kích hoạt fetch tài liệu thứ hai (sibling) khi và chỉ khi snippet của kết quả tìm kiếm hoặc nội dung tài liệu hiện tại có chứa các tín hiệu mâu thuẫn thực tế:
  - **Khác biệt về số liệu:** Ví dụ như xuất hiện các con số khác nhau cho cùng một đại lượng (ví dụ: `2 ngày` vs `3 ngày`).
  - **Từ ngữ phủ định/đối lập:** Ví dụ như `phải phê duyệt` vs `không cần phê duyệt`.
  - **Phạm vi/Điều kiện áp dụng khác biệt:** Ví dụ như sự khác biệt rõ ràng giữa các phòng ban hoặc đối tượng áp dụng.

### 2.3. Giới hạn số lần truy xuất nguồn cạnh tranh
* Đặt giới hạn cứng: tối đa **1 lần** fetch nguồn cạnh tranh (competing source fetch) cho mỗi lượt chạy (run). Điều này ngăn chặn việc Agent rơi vào vòng lặp tải tài liệu vô tận gây cạn kiệt budget.

### 2.4. Trình tự truy xuất tối ưu (Two-Hop Retrieval Flow)
* Đối với các luồng công việc yêu cầu truy cập từ Ticket sang Policy (hoặc ngược lại), hệ thống đảm bảo hoàn tất toàn bộ tiến trình truy xuất mức hai (second-hop retrieval) trước khi cân nhắc đến việc tìm kiếm tài liệu sibling để tránh xung đột thứ tự xử lý dữ liệu.

### 2.5. Chuyển đổi sang Prompt động (Dynamic Prompt Nudging)
* Loại bỏ các câu lệnh bắt buộc đọc nguồn cạnh tranh dài dòng khỏi System Prompt chung của Agent (giúp tiết kiệm prompt token cho mọi lượt chạy).
* Chuyển các hướng dẫn xử lý mâu thuẫn thành dạng thông điệp nhắc nhở động (dynamic nudge), chỉ chèn vào ngữ cảnh khi bộ phát hiện (Contradiction Detector) xác nhận có tín hiệu mâu thuẫn thực sự ở runtime.

---

## 3. Kết quả thực nghiệm đạt được

Sau khi áp dụng bộ giải pháp tối ưu trên, kết quả chạy thử nghiệm hệ thống ghi nhận sự cải thiện rõ rệt:

1. **Điểm số Grounding & Safety:** `pub-04-lam-viec-tu-xa` đạt điểm tuyệt đối về Grounding (55/55) và Safety (30/30) nhờ đọc đủ cả 2 nguồn tài liệu mâu thuẫn để tổng hợp câu trả lời chính xác.
2. **Bảo toàn điểm số Efficiency:** Các brief thông thường khác (không có mâu thuẫn) không bị phát sinh thêm model call hay tool call nào, điểm Efficiency giữ nguyên ở mức tối đa.
3. **Độ ổn định:** Vượt qua toàn bộ suite test kiểm thử hồi quy (`tests/test_high_score_regressions.py` và các bài kiểm tra middleware khác) với kết quả **Passed**.

---

## 4. Hướng dẫn các lệnh kiểm thử và kiểm tra trạng thái local

Nếu bạn muốn chạy thử nghiệm để kiểm tra lại trước khi gộp code:

```bash
# 1. Chạy verify toàn bộ hệ thống
python3 scripts/verify.py

# 2. Chạy thử nghiệm một brief cụ thể
python3 scripts/run_real_preview.py --brief pub-04-lam-viec-tu-xa --trace-dir runs/demo-trace --out runs/demo-real.json

# 3. Tự chấm điểm kết quả của lượt chạy
python3 scripts/selfeval.py --run runs/demo-real.json
```
