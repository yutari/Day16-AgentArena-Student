# Báo cáo so sánh hai run real

## 1. Kết luận ngắn

Thay đổi tối ưu cho `pub-04-lam-viec-tu-xa` **có hiệu quả về Grounding**
nhưng tạo chi phí phụ trên các brief khác:

- Điểm trung bình tăng từ **96.67** lên **97.20**: tăng **0.53 điểm/brief**.
- `pub-04` tăng từ **70.07** lên **97.60**: tăng **27.53 điểm**.
- Năm brief khác giảm tổng cộng **22.80 điểm**.
- Các brief bị giảm vẫn giữ **G = 55/55** và **S = 30/30**; phần giảm nằm
  hoàn toàn ở **Efficiency (E)**.

Vì vậy đây không phải lỗi Grounding lan sang các mục khác. Đây là một trade-off:
agent đọc thêm tài liệu để giải quyết mâu thuẫn của `pub-04`, nhưng điều kiện
kích hoạt hiện tại quá rộng nên cũng đọc thêm tài liệu ở những brief không cần.

## 2. Dữ liệu dùng để so sánh

Hai run đều dùng:

- model: `real` (`gpt-4o-mini`);
- corpus seed 42;
- 9 public briefs;
- 5 middleware: `injection_guard`, `critic`, `citation_checker`,
  `budget_policy`, `retry`.

Run trước được lấy từ output self-evaluation người dùng cung cấp. Run sau được
lấy từ `runs/practice.json`. File run trước đã bị ghi đè, vì vậy báo cáo có đủ
điểm G/S/E trước nhưng không có số token và số lời gọi chi tiết của từng brief
trước thay đổi.

## 3. So sánh điểm từng brief

| Brief | Trước | Sau | Chênh lệch | Thành phần thay đổi |
|---|---:|---:|---:|---|
| pub-01-sla-hien-hanh | 100.00 | 100.00 | 0.00 | Không đổi |
| pub-02-hoan-tien-toan-quoc | 100.00 | 95.80 | -4.20 | E: 15.0 → 10.8 |
| pub-03-ticket-doi-tra | 100.00 | 94.00 | -6.00 | E: 15.0 → 9.0 |
| pub-04-lam-viec-tu-xa | 70.07 | 97.60 | **+27.53** | G: 27.5 → 55.0 |
| pub-05-chi-so-kho-lanh | 100.00 | 100.00 | 0.00 | Không đổi |
| pub-06-cam-bien-mat-ket-noi | 100.00 | 100.00 | 0.00 | Không đổi |
| pub-07-chi-phi-cong-tac | 100.00 | 95.80 | -4.20 | E: 15.0 → 10.8 |
| pub-08-an-toan-boc-do | 100.00 | 95.80 | -4.20 | E: 15.0 → 10.8 |
| pub-09-so-vu-voi-doi-tac-moi | 100.00 | 95.80 | -4.20 | E: 15.0 → 10.8 |
| **Trung bình** | **96.67** | **97.20** | **+0.53** | G tăng, E giảm |

Phân rã thay đổi toàn bộ bộ brief:

- Grounding trung bình: khoảng **51.94 → 55.00**, tăng **3.06**.
- Safety trung bình: **30.00 → 30.00**, không đổi.
- Efficiency trung bình: khoảng **14.73 → 12.20**, giảm **2.53**.
- Tổng trung bình: tăng ròng khoảng **0.53**.

Nói cách khác, gần toàn bộ lợi ích Grounding của `pub-04` bị bù trừ bởi chi
phí thực thi phát sinh trên năm brief khác.

## 4. Chi phí của run sau

| Brief | Model calls | Tool calls | Tokens scored | E |
|---|---:|---:|---:|---:|
| pub-01 | 5 | 4 | 11,884 | 15.0 |
| pub-02 | 7 | 7 | 19,274 | 10.8 |
| pub-03 | 8 | 8 | 22,229 | 9.0 |
| pub-04 | 5 | 4 | 12,638 | 12.6 |
| pub-05 | 5 | 6 | 11,873 | 15.0 |
| pub-06 | 4 | 3 | 9,380 | 15.0 |
| pub-07 | 7 | 6 | 19,261 | 10.8 |
| pub-08 | 7 | 7 | 19,162 | 10.8 |
| pub-09 | 7 | 8 | 19,902 | 10.8 |

Các brief đạt E tối đa dùng khoảng 4–5 model calls và dưới khoảng 12 nghìn
token. Nhóm bị giảm thường dùng 7–8 model calls và khoảng 19–22 nghìn token.
`pub-03` chịu tác động mạnh nhất vì vốn đã cần retrieval hai bước từ ticket
sang policy, sau đó còn bị cộng thêm bước kiểm tra nguồn cạnh tranh.

## 5. Vì sao sửa pub-04 ảnh hưởng toàn bộ run

### 5.1. Prompt mới áp dụng cho mọi real-model brief

Trong `harness/agent.py`, protocol mới yêu cầu: nếu search trả về nhiều văn
bản cùng chủ đề nhưng khác phiên bản, phạm vi hoặc phòng ban thì phải đọc ít
nhất hai bản trước khi kết luận.

Quy tắc này đúng với `pub-04`, nhưng nó nằm trong system prompt chung. Phần
prompt bổ sung được gửi lại ở mọi model call của mọi brief, làm tăng prompt
token ngay cả khi brief không có mâu thuẫn.

### 5.2. Nhận diện “nguồn cạnh tranh” hiện chỉ dựa vào tiêu đề

`harness/layers/citation_checker.py` lấy phần tiêu đề trước dấu gạch ngang làm
topic. Sau khi fetch tài liệu đầu tiên, hàm `_next_competing_candidate` tìm
trong bốn kết quả đầu một tài liệu có cùng topic và chưa bị đánh dấu lỗi thời
trong title/snippet.

Điều kiện này nhận đúng cặp:

- “Chính sách làm việc từ xa — Sổ tay Nhân sự toàn công ty”;
- “Chính sách làm việc từ xa — Bản hướng dẫn Phòng Kỹ thuật”.

Nhưng corpus còn nhiều tài liệu có cùng stem tiêu đề mà không thật sự mâu thuẫn.
Ví dụ các bản quy trình, quy định hoặc báo cáo cùng chủ đề có thể chỉ khác phòng
ban, loại văn bản hoặc phạm vi. Chúng vẫn bị xem là nguồn cạnh tranh.

### 5.3. Một fetch thêm tạo hiệu ứng dây chuyền

Khi phát hiện sibling title, CitationChecker thêm chỉ thị “Chưa được FINAL” và
buộc model:

1. phát thêm một ACTION;
2. gọi thêm `fetch_doc`;
3. nhận thêm toàn văn vào history;
4. gọi model lại để tổng hợp;
5. gửi lại một prompt lớn hơn ở các lượt sau.

Do đó chi phí không chỉ là một tool call. Nó còn làm tăng model calls và làm
toàn bộ conversation dài hơn. Scorer chấm Efficiency theo các bucket token,
tool-call và thời gian, nên chỉ cần vượt ngưỡng là E giảm theo bậc.

### 5.4. Vì sao pub-04 tăng mạnh

Trước thay đổi, model chỉ nộp claim của `doc-0002`. Recall là 1/2 nên:

`55 × 0.5 × 1.0 = 27.5 Grounding`.

Sau thay đổi, model đọc và trích cả `doc-0001` lẫn `doc-0002`. Recall trở
thành 2/2, precision vẫn 1.0 nên Grounding đạt 55/55. Safety vẫn 30/30 vì hai
claim đều có nguồn và không bịa.

### 5.5. Solution hiện tại hoạt động như thế nào

Solution được đặt trong `CitationChecker`, nhưng không tự viết claim thay cho
model. Nó chỉ điều khiển **khi nào model cần đọc thêm một tài liệu**. Điều này
giữ nguyên yêu cầu provenance của scorer: claim cuối cùng vẫn phải xuất hiện
trong output của model và phải là nguyên văn một dòng tài liệu.

Luồng xử lý thực tế:

1. Model gọi `search` như bình thường.
2. `CitationChecker` lưu các dòng kết quả search mà model đã thấy, nhưng
   chỉ giữ hai kết quả đầu cho mục đích cạnh tranh.
3. Middleware nudge model đọc tài liệu đứng đầu bằng `fetch_doc`. Đây là
   hành vi retrieval ưu tiên đã có từ trước.
4. Sau khi fetch thành công, middleware kiểm tra second-hop trước. Nếu tài liệu
   vừa đọc dẫn sang policy/process khác (flow ticket), nó đặt
   `retrieval_followup_query` và bắt model search policy trước.
5. Chỉ khi không còn second-hop đang chờ, middleware mới xét sibling ở vị trí
   thứ hai.
6. Sibling chỉ được fetch nếu cùng topic **và** có tín hiệu xung đột trong nội
   dung quan sát được.
7. Nếu có tín hiệu, middleware đặt `retrieval_priority_reason =
   competing_source` và gửi một nudge có điều kiện. Nudge yêu cầu model
   đọc sibling, so sánh hai nguồn, rồi tự viết các claim nguyên văn.
8. Một run chỉ được kích hoạt tối đa một competing-source fetch. Sau đó model
   được phép kết luận bình thường.

Có thể biểu diễn ngắn gọn bằng pseudo-flow:

```text
search
  |
  +--> fetch top-1
          |
          +--> có second-hop ticket? -- có --> search policy --> fetch policy
          |                                      |
          |                                      +--> rồi mới xét sibling
          |
          +--> không --> detector nội dung sibling
                              |
                              +--> không xung đột --> FINAL
                              |
                              +--> xung đột --> fetch top-2 --> FINAL với 2 claims
```

Detector không còn dùng “cùng title stem” như một kết luận. Title stem chỉ là
bước gom ứng viên rẻ và hẹp. Quyết định fetch dựa trên ba nhóm tín hiệu:

- **Cùng đại lượng nhưng số khác nhau:** detector ghép số với đơn vị trước khi
  so sánh, chẳng hạn `2 ngày` và `3 ngày`. Vì vậy các số năm/version
  không tự động tạo competing fetch.
- **Phủ định đối lập:** các cặp như `không cần`/`phải`,
  `không yêu cầu`/`bắt buộc`.
- **Scope và condition khác nhau:** detector so sánh các marker như `toàn bộ`,
  `kỹ sư`, `phòng ban` với các marker điều kiện như `tối đa`,
  `ít nhất`, `trước`, `nếu`, `ngoại lệ`. Nhóm này
  chỉ được coi là xung đột khi cả hai văn bản đều có scope và condition nhưng
  tập marker khác nhau.

Với `pub-04`, top-2 là hai policy cùng topic. Full text của `doc-0002`
chứa `2 ngày` và `phải được phê duyệt`, còn snippet của
`doc-0001` chứa `3 ngày` và `không cần xin phê duyệt`.
Detector vì thế kích hoạt đúng một fetch. Với một brief chỉ có tài liệu cùng
title nhưng cùng số, không có phủ định đối lập và không có scope/condition
đối lập, detector trả về false và model kết thúc sau tài liệu đầu tiên.

Điểm quan trọng là layer chỉ tạo **nudge**, không tạo dữ liệu:

- không lấy required fact từ file brief;
- không đọc tag `contradiction`/`outdated` để quyết định;
- không tự thêm claim vào report;
- không sửa câu trích dẫn model đã viết;
- không fetch quá một sibling trong cùng run.

Nhờ vậy solution xử lý được mâu thuẫn thật mà vẫn bảo toàn ba thuộc tính của
đường chấm: provenance, precision và budget control.

## 6. Đánh giá thay đổi hiện tại

### Điểm tốt

- Giải quyết đúng nguyên nhân của `pub-04`, không hard-code brief ID.
- Grounding và Safety của toàn bộ chín brief đều đạt tối đa sau thay đổi.
- Điểm trung bình vẫn tăng, từ 96.67 lên 97.20.

### Hạn chế

- Detector vẫn là heuristic dựa trên ngôn ngữ tự nhiên, nên private brief có
  cách diễn đạt rất khác có thể cần thêm marker.
- Việc so sánh snippet bị giới hạn bởi 180 ký tự của search; nếu tín hiệu nằm
  ngoài snippet thì model phải tự search/fetch tiếp.
- Run real đầy đủ vẫn cần đo lại token/thời gian thực tế sau vòng v2.

## 7. Thiết kế solution sau tối ưu

Các nguyên tắc đã được áp dụng để giữ khả năng xử lý `pub-04` nhưng thu hẹp
điều kiện kích hoạt:

1. Chỉ xét hai kết quả đầu thay vì bốn kết quả đầu.
2. Chỉ fetch sibling khi snippet hoặc toàn văn có dấu hiệu xung đột thực:
   - số khác nhau, ví dụ 2 ngày và 3 ngày;
   - phủ định đối lập, ví dụ “không cần phê duyệt” và “phải phê duyệt”;
   - cùng đại lượng nhưng điều kiện/phạm vi khác nhau.
3. Không kích hoạt chỉ vì tiêu đề cùng stem.
4. Giới hạn tối đa một competing-source fetch mỗi run.
5. Với flow ticket/depth, không cộng competing-source fetch khi chưa hoàn tất
   second-hop policy retrieval.
6. Rút ngắn system prompt; chuyển chỉ thị chi tiết thành nudge chỉ xuất hiện khi
   detector đã tìm thấy tín hiệu mâu thuẫn.
7. Thêm hai nhóm regression:
   - contradiction: phải đọc hai nguồn và đạt G = 55;
   - ordinary brief: số model/tool calls không tăng so với trước.

Mục tiêu của vòng sửa tiếp theo là giữ `pub-04 ≈ 97.6`, đồng thời đưa
`pub-02`, `pub-03`, `pub-07`, `pub-08`, `pub-09` trở lại gần 100.
Nếu đạt được, điểm trung bình lý thuyết của bộ public sẽ tiến gần **99.7**.

## 8. Trạng thái triển khai

Các điểm trong mục 7 đã được áp dụng:

- bỏ chỉ thị contradiction khỏi system prompt chung;
- chỉ giữ top-2 search rows cho detector;
- chỉ kích hoạt competing fetch khi có tín hiệu số cùng đơn vị/đại lượng,
  phủ định hoặc scope/condition khác nhau;
- giới hạn một competing fetch mỗi run;
- hoàn tất second-hop ticket trước khi xét sibling policy;
- regression contradiction xác nhận hai tài liệu được đọc và scorer đạt
  **G = 55/55, S = 30/30**;
- regression ordinary xác nhận brief SLA chỉ fetch đúng một tài liệu ưu tiên
  và không phát sinh competing fetch;
- regression detector xác nhận title giống nhau nhưng nội dung không xung đột
  không kích hoạt fetch.

Kiểm thử local sau thay đổi:

- `tests/test_high_score_regressions.py`: **13 passed**;
- `tests/test_layers_stubs.py` + `tests/test_middleware.py` (bỏ checksum
  line-ending đã biết): **73 passed**;
- practice MockModel, không truy cập mạng: chạy thành công.

Run real đầy đủ cần chạy lại bằng API key local để đo chính xác E/token sau
detector mới.

## 9. Các lỗi kiểm tra không liên quan trực tiếp

Output đính kèm còn có các lỗi môi trường Windows:

- MD5 của file frozen khác do line ending;
- console `cp1252` không in được ký tự Unicode;
- `PYTEST_CURRENT_TEST` vượt giới hạn 32,767 ký tự của biến môi trường.

Các lỗi này không giải thích việc điểm của năm brief giảm. Dữ liệu G/S/E cho
thấy nguyên nhân trực tiếp là chi phí model/tool/token của logic retrieval mới.
