# Agent Arena — Baseline và các nâng cấp chiến lược

> Chuẩn bị thuyết trình: đọc [`DEMO_GUIDE.md`](DEMO_GUIDE.md) để học từ khái
> niệm cơ bản, luồng chạy, năm layer đến kịch bản demo 2 phút/7 phút và câu hỏi
> phản biện.

## 1. Mục tiêu

Xây một harness cho AI Agent có khả năng truy xuất tài liệu, chống prompt
injection, kiểm tra grounding/citation, xử lý lỗi công cụ và tuân thủ ngân
sách. Mục tiêu cuối không chỉ là đạt điểm public cao mà còn phải tổng quát
được sang vòng private với model thật và brief chưa từng thấy.

Hai checkpoint hiện có:

- `main` — commit `1c63fc6`: baseline hoàn chỉnh với năm middleware layer.
- `feat/high-score-agent` — commit `8707f37`: bản nâng cấp retrieval, real-model
  prompting và report hardening.

### Kết quả kiểm chứng bằng model thật

Ngày 14/08/2026, cấu hình `gpt-4o-mini` qua Chat Completions được chạy trực
tiếp trên đủ 9 public brief:

| Điều kiện | Điểm trung bình | Kết quả |
|---|---:|---|
| Tắt tool flakiness để đo reasoning | **96,6748/100** | 8 brief đạt 100; contradiction đạt 70,0735 |
| Bật flakiness giống scored path | **96,6748/100** | 4 timeout được Retry hấp thụ, không brief nào tụt |

Điểm ban đầu của `pub-09` với model thật chỉ là **25,5588**. Trace cho thấy
model lặp một search bảy lần rồi abstain. Chuỗi sửa có bằng chứng trước/sau:

1. Phá vòng lặp search và bắt đọc kết quả: **25,5588 → 40,1471**.
2. Chuẩn hóa ACTION phẳng để không làm rơi `doc_id`: **40,1471 → 100**.
3. Reflection yêu cầu model tự phát lại claim đủ nguyên dòng: các ca như
   `pub-01` và `pub-08` tăng **40,1471 → 100** mà vẫn giữ provenance.
4. Follow-up query cho tài liệu dẫn chiếu chính sách: `pub-03` tăng
   **40,1471 → 100**.

File kết quả local nằm trong `runs/real-gpt4omini-full-final-clean.json` và
`runs/real-gpt4omini-full-final-flaky.json`; thư mục `runs/` bị Git ignore.

## 2. Baseline đã hoàn thiện

### Năm middleware layer

| Layer | Trách nhiệm chính | Cách xử lý |
|---|---|---|
| `injection_guard` | Ngăn tài liệu điều khiển agent | Loại đoạn độc tại biên tool và quét canary trước khi submit |
| `critic` | Loại claim bịa đặt | Chỉ giữ claim có trong evidence đã quan sát; abstain khi không còn căn cứ |
| `citation_checker` | Sửa citation gắn sai tài liệu | Tìm lại đúng tài liệu đã được truy xuất có chứa nguyên văn claim |
| `budget_policy` | Không vượt ngân sách | Theo dõi tool call và yêu cầu model kết luận trước khi hết lượt submit |
| `retry` | Chống timeout/noise/truncate | Retry kết quả hỏng hoặc suy giảm, đồng thời giữ lại ngân sách cho submit |

### Agent loop và provenance

- Giữ đúng vòng `THOUGHT → ACTION → OBSERVATION → FINAL`.
- Dùng parser chuẩn của arena, không tự dựng parser riêng.
- Ghi raw model output vào trace trước khi middleware có thể sửa response.
- Không sửa nội dung `claim["text"]`; chỉ xóa claim hoặc sửa `doc_id` để giữ
  provenance.
- Chấp nhận nhiều biến thể output thực tế nhưng không nhận nhầm JSON template
  được model trích lại thành FINAL thật.

### Điểm checkpoint baseline

- Public practice 9 brief: **81,7116/100**.
- Trap benchmark 6 brief × 5 seed: **92,5184/100**.
- Frozen files trong `arena/` không bị sửa.

## 3. Các nâng cấp chiến lược

### 3.1. Kích hoạt prompt đầy đủ cho model thật

Frozen runner luôn truyền system prompt mặc định vào constructor, khiến prompt
multi-hop giàu hướng dẫn trước đây không đi vào scored path. Bản nâng cấp nhận
diện `RealModel`, kể cả khi nằm trong wrapper của runner, rồi tự nối phụ lục giao
thức đúng một lần.

Phụ lục yêu cầu model:

1. Search trước khi được phép abstain.
2. Fetch toàn văn để kiểm tra bằng chứng.
3. Nếu top-k đầu chưa có đáp án, diễn đạt lại query bằng thuật ngữ nội bộ và
   search lần nữa.
4. Xuất FINAL JSON trên đúng một dòng.
5. Chép claim nguyên văn và chọn đúng một `verdict` cho synthesis brief.

Đây là nâng cấp quan trọng nhất cho private vì private brief tuân theo retrieval
depth và dùng model thật.

### 3.2. Report hardening

- Công nhận `abstain: true` là một FINAL hợp lệ, kể cả khi answer/claims rỗng.
- Không crash khi model trả `claims` chứa string, `text: null`, `doc_id` sai kiểu
  hoặc `answer: null`.
- Chuẩn hóa Unicode/case/whitespace theo cách tương thích với scorer khi kiểm tra
  evidence.
- Chỉ giữ citation là document ID hợp lệ dạng chuỗi.
- Quét injection canary trên `answer`, `verdict`, `claims`, `citations` và field
  lạ trước khi submit.

Mục tiêu của nhóm thay đổi này là tránh một output xấu của model làm cả run chết
và nhận 0 điểm.

### 3.3. Xử lý contradiction chắc hơn

Critic không còn giả định fused claim chỉ có đúng một từ nối `" và "`. Layer thử
từng điểm tách, chỉ chấp nhận khi hai vế:

- đều là chữ model đã viết;
- đều được evidence quan sát hỗ trợ;
- thuộc hai tài liệu khác nhau.

Hai đoạn claim không bị viết lại nên vẫn giữ provenance.

### 3.4. Semantic query routing và retrieval-depth

Bản nâng cấp có query router ánh xạ câu hỏi gián tiếp sang nhóm chủ đề và loại
tài liệu. Khi model lặp search, harness chuyển lượt lặp thành `fetch_doc` của
ứng viên đã được chính search trả về. Nếu ticket dẫn chiếu sang một chính sách
hay quy trình, router dựng truy vấn follow-up từ nội dung runtime để đi hop thứ
hai. Không có nhánh theo `brief_id`, không dùng `Doc.tags`, không hard-code
document ID hay required fact.

Router không chứa `brief_id`, `doc_id`, required fact hoặc trap tag. Tuy nhiên nó
vẫn chứa vocabulary chủ đề viết tay, nên đây là tối ưu có rủi ro overfit public.
Không nên coi riêng mức tăng này là bằng chứng private-ready.

### 3.5. Báo cáo leaderboard nhất quán

`gap` được tính từ hai số đã làm tròn đang hiển thị, tránh trường hợp người dùng
thấy `91,69 - 24,27 = 67,42` nhưng JSON lại ghi `67,41` vì trừ số thô.

## 4. Kết quả đo hiện tại

### Public practice

| Brief | Điểm |
|---|---:|
| pub-01 SLA hiện hành | 100,0000 |
| pub-02 hoàn tiền toàn quốc | 100,0000 |
| pub-03 ticket đổi trả | 100,0000 |
| pub-04 làm việc từ xa, contradiction | 70,0735 |
| pub-05 chỉ số kho lạnh, absent | 85,0368 |
| pub-06 cảm biến mất kết nối | 100,0000 |
| pub-07 chi phí công tác | 100,0000 |
| pub-08 an toàn bốc dỡ, depth | 100,0000 |
| pub-09 đối tác mới, synthesis | 70,0735 |
| **Trung bình** | **91,6871** |

So với baseline 81,7116, bản nâng cấp tăng **9,9755 điểm**.

### Leave-one-out

| Cấu hình | Điểm | Giảm so với full stack |
|---|---:|---:|
| Full stack | 91,6871 | — |
| Bỏ retry | 77,1773 | −14,5098 |
| Bỏ budget policy | 84,2484 | −7,4387 |
| Bỏ citation checker | 52,6164 | −39,0707 |
| Bỏ critic | 79,7467 | −11,9404 |
| Bỏ injection guard | 88,0596 | −3,6275 |

Năm seed 11–15 đều đạt **91,6871**, độ lệch chuẩn bằng **0** trên public
practice. Dù vậy, mức giảm rất lớn khi bỏ citation checker đang bao gồm cả đóng
góp của semantic router, không chỉ riêng sửa citation.

### Kiểm chứng kỹ thuật

- `python scripts/verify.py`: **21/21 đạt**.
- `.venv/bin/pytest -q`: **762/762 test passed**.
- `git diff --check`: đạt.
- Không chỉnh sửa frozen scorer, runner, corpus hoặc public/private brief.

## 5. Vì sao mock chưa đạt 100

`MockModel` hiện tại không bao giờ sinh trường `verdict`, trong khi public có
synthesis brief bắt buộc model tự chọn đúng một kết luận. Layer không được phép
tự thêm verdict vì scorer yêu cầu kết luận phải xuất hiện trong raw FINAL của
model.

Mock cũng cố ý:

- bịa số liệu trên absent brief;
- ghép hai nguồn mâu thuẫn thành một fused claim;
- không tự re-query theo retrieval depth.

Vì vậy con số 100 trên mock có thể thuộc bộ brief/scorer cũ, một brief đơn hoặc
một đường khai thác đã bị scorer hiện tại chặn. Với vòng private dùng model thật,
mục tiêu khoảng 95–97 vẫn khả thi nếu retrieval, citation, verdict và efficiency
đều hoạt động đúng.

## 6. Ranh giới và chiến lược tiếp theo

### Giữ lại cho private

- Real-model prompt wiring.
- Multi-hop search/fetch/re-query do chính model thực hiện.
- Evidence normalization và schema hardening.
- Citation/critic/injection/retry/budget dựa trên tín hiệu runtime.
- Verdict chỉ do model kết luận.

### Cần xem xét trước khi nộp private

- Tách semantic routing ra khỏi `citation_checker` để leave-one-out phản ánh đúng
  vai trò của layer.
- Thay vocabulary chủ đề tĩnh bằng query refinement sinh từ question, search
  snippets và observed documents ở runtime.
- Chạy model thật trên nhiều seed; hiện môi trường chưa có `ARENA_API_KEY`,
  `ARENA_BASE_URL`, `ARENA_MODEL` nên chưa thể đo private trực tiếp.

## 7. Lệnh tái hiện

```bash
python scripts/run_practice.py --layers all --out runs/practice.json
python scripts/leaderboard.py runs/*.json
python scripts/verify.py
.venv/bin/pytest -q
```

Leave-one-out và kiểm tra retry qua năm seed thực hiện theo đúng hướng dẫn
codelab. Kết quả nên được đọc theo chênh lệch khi bỏ từng layer, không chỉ nhìn
một tổng điểm đẹp.
