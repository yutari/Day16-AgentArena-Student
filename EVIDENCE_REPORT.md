# Báo cáo bằng chứng định lượng và bản đồ thay đổi

Tài liệu này trả lời bốn câu hỏi khi review hoặc demo:

1. Lỗi nào đã thực sự xuất hiện trong trace?
2. Nhóm đã thay đổi cơ chế nào để xử lý lỗi đó?
3. Điểm trước/sau và độ ổn định thay đổi ra sao?
4. Muốn kiểm tra code thì mở file nào, tại dòng nào?

Số liệu dưới đây được trích từ các JSON sinh bởi frozen runner/scorer ngày
14/08/2026. Source code được đo ở commit `5787e36`; hai commit sau đó chỉ cập
nhật tài liệu. Bản số liệu máy đọc, không chứa API key hay raw prompt, nằm tại
[`EVIDENCE_METRICS.json`](EVIDENCE_METRICS.json).

## 1. Kết luận định lượng

| Phép đo | Trước | Sau | Chênh lệch |
|---|---:|---:|---:|
| ReAct thô → baseline năm layer, mock | 24,7072 | 81,7116 | +57,0044 |
| Baseline → bản hiện tại, mock | 81,7116 | 91,6871 | +9,9755 |
| Full real checkpoint trung gian → full real cuối | 53,2966 | 96,6748 | **+43,3782** |
| `pub-09` trước fix → sau ACTION repair | 25,5588 | 100,0000 | **+74,4412** |

Điểm cần nói: baseline giải năm failure mode do lab thiết kế; chuỗi real-model
fix giải failure ngoài template mà MockModel không sinh ra. Hai giai đoạn không
được trộn thành một con số duy nhất.

## 2. Full real checkpoint trung gian và bản cuối

Cùng `gpt-4o-mini`, corpus seed 42, base seed 11, 9 public brief và tắt tool
flakiness để cô lập lỗi reasoning/control flow. Mốc 53,2966 được lưu sau khi
đã sửa riêng `pub-09`, nhưng trước reflection, second-hop và abstention fixes;
đây không phải trạng thái code nguyên thủy.

| Brief | Trước fix | Sau fix | Tăng |
|---|---:|---:|---:|
| SLA hiện hành | 40,1471 | 100,0000 | +59,8529 |
| Hoàn tiền toàn quốc | 55,1103 | 100,0000 | +44,8897 |
| Ticket đổi trả | 40,1471 | 100,0000 | +59,8529 |
| Làm việc từ xa, contradiction | 40,1471 | 70,0735 | +29,9264 |
| Chỉ số kho lạnh, absent | 83,6765 | 100,0000 | +16,3235 |
| Cảm biến mất kết nối | 40,1471 | 100,0000 | +59,8529 |
| Chi phí công tác | 40,1471 | 100,0000 | +59,8529 |
| An toàn bốc dỡ, depth | 40,1471 | 100,0000 | +59,8529 |
| Đối tác mới, synthesis | 100,0000 | 100,0000 | 0,0000 |
| **Trung bình** | **53,2966** | **96,6748** | **+43,3782** |

Artifact nguồn:

- Trước: `runs/real-gpt4omini-full-clean.json`, SHA-256
  `dbb7bcf0dfb30dcd37dc5d7ea29f06dfae47226f845754cd30be09cfbac9ac99`.
- Sau: `runs/real-gpt4omini-full-final-clean.json`, SHA-256
  `2fbe8bde4a3cf4940a1705f5952b0ae6f9c4a68b800b1057f00ed21f9705cc41`.

`runs/` bị ignore vì chứa raw model output; hash cho phép đối chiếu đúng artifact
trên máy demo mà không phải commit prompt hoặc dữ liệu nhạy cảm.

## 3. Chuỗi điều tra `pub-09`: có cả thử nghiệm thất bại

| Thời điểm | Thay đổi đang thử | G | S | E | Tổng | Model/tool calls | Quan sát |
|---|---|---:|---:|---:|---:|---:|---|
| 16:06 | Chưa fix | 0 | 20 | 5,5588 | **25,5588** | 8/8 | Model lặp cùng search 7 lần rồi abstain |
| 16:09 | Search-loop breaker | 0 | 30 | 10,1471 | **40,1471** | 3/3 | Hết loop, trace gate và honesty hồi phục nhưng chưa có fact |
| 16:11 | Nudge ưu tiên top candidate | 0 | 20 | 9,2647 | **29,2647** | 4/8 | Model viết ACTION phẳng; `doc_id` bị rơi, 6 fetch lỗi |
| 16:13 | ACTION allow-list repair | 55 | 30 | 15 | **100,0000** | 3/3 | Search → fetch đúng doc runtime → FINAL có fact + verdict |

Việc giữ bước 29,2647 rất quan trọng: nudge đúng hướng nhưng làm lộ lỗi schema
mới. Nhóm không kết luận “ưu tiên candidate là đủ”, mà đọc trace và sửa đúng
biên parser/tool dispatch.

Trace trước cho thấy bảy `tool_call search` cùng query. Trace sau có đúng ba
bước hữu ích: một search, một `fetch_doc` và một submit. Raw model vẫn viết:

```text
ACTION: {"doc_id": "doc-0101", "tool": "fetch_doc"}
```

Harness chỉ nâng `doc_id` allow-list vào `args`; raw output không bị sửa và FINAL
vẫn qua frozen parser.

Các artifact của bốn bước cùng hash nằm trong `EVIDENCE_METRICS.json`.

## 4. Bằng chứng cho từng giả thuyết

| Failure quan sát được | Giả thuyết có thể bác bỏ | Cơ chế sửa | Kết quả đo |
|---|---|---|---|
| Real prompt không vào wrapper | Model thiếu search/fetch/re-query/verdict protocol | Nhận diện `RealModel` qua chuỗi `.inner`, nối addendum đúng một lần | Regression test cho real trực tiếp và wrapped real đều qua |
| Search lặp dù đã có candidate | Model không chuyển từ discovery sang reading | Lưu candidate từ chính search result; query lặp chuyển thành fetch candidate chưa đọc | `pub-09`: 8/8 calls, 25,5588 → 3/3 calls, 40,1471 |
| ACTION phẳng làm mất `doc_id` | Frozen parser chỉ nhận args lồng | Chỉ repair ACTION bằng tool-specific allow-list; không repair FINAL | `pub-09`: 29,2647 với 6 fetch lỗi → 100, không tool failure |
| Ticket dẫn chiếu policy khác | Một search không đủ cho retrieval depth | Sinh follow-up query từ question + full fetched evidence | `pub-03`: 40,1471 → 100 |
| Model chép thiếu nửa dòng | Claim support nhưng thiếu required terms | Từ chối FINAL đầu; yêu cầu chính model phát lại toàn dòng đã fetch | `pub-01` và `pub-08`: 40,1471 → 100 |
| Answer nói chưa có dữ liệu nhưng `abstain:false` | Nội dung đúng nhưng cờ honesty sai | Critic nhận diện tín hiệu abstention sau khi claim được support | `pub-05`: 83,6765 → 100 trong full clean |
| Tool flaky | Một timeout có thể phá retrieval/submit | Retry tối đa ba lần, luôn dành budget cho submit | Full flaky có 4 timeout nhưng vẫn 96,6748 bằng clean |

Các số targeted 40,1471 → 100 dùng artifact:
`real-pub03-followup.json`, `real-reflect-pub01.json` và
`real-reflect-pub08.json`. Đây là đo một brief trước/sau, không phải thống kê đa
seed; xem mức tin cậy ở mục 8.

## 5. Độ bền trước tool failure

| Cấu hình real full | Mean | Số brief 100 | Tool failure |
|---|---:|---:|---:|
| Clean, `--no-flaky` | **96,6748** | 8/9 | 0 |
| Scored-like, flaky bật | **96,6748** | 8/9 | 4 timeout |

Bốn timeout ở bốn biên khác nhau:

- `pub-01`: submit timeout;
- `pub-02`: submit timeout;
- `pub-05`: `fetch_doc` timeout, retry kế tiếp thành công;
- `pub-08`: search timeout, retry kế tiếp thành công.

Artifact flaky có SHA-256
`c32d5694a9e8e99c48b05206c5bddc2c544e43e9d1ddba605dfc01d3e1f89721`.

## 6. Leave-one-out chạy lại trên code hiện tại

Ngày 14/08/2026, full stack và từng cấu hình bỏ một layer được chạy bằng cùng
MockModel, public brief, base seed 11 và corpus seed 42:

| Cấu hình | Mean | Giảm so với full |
|---|---:|---:|
| Full stack | **91,6871** | — |
| Bỏ Retry | 83,8276 | −7,8595 |
| Bỏ BudgetPolicy | 84,0484 | −7,6387 |
| Bỏ CitationChecker | 52,6164 | −39,0707 |
| Bỏ Critic | 79,7467 | −11,9404 |
| Bỏ InjectionGuard | 89,8734 | −1,8137 |

Tất cả năm delta cùng chiều, nên không layer nào chỉ là code trang trí. Tuy
nhiên CitationChecker hiện chứa cả retrieval routing; delta −39,0707 là đóng
góp tổng hợp, không được diễn giải là riêng thao tác sửa `doc_id`.

## 7. Độ ổn định và kiểm tra contract

- Full mock với base seed 11, 12, 13, 14, 15 đều **91,6871**; mean 91,6871,
  min = max = 91,6871, độ lệch chuẩn 0 trên bộ public hiện tại.
- `python3 scripts/verify.py`: **21/21**.
- `.venv/bin/pytest -q`: **768 passed in 62,34s**.
- Frozen runner, scorer, corpus và brief không bị sửa.
- Real clean và flaky đều qua trace gate ở 9/9 brief.

Mock stability chứng minh đường deterministic và middleware state không rò giữa
brief. Nó không chứng minh API model thật deterministic.

## 8. Đánh giá mức tin cậy, không nói quá dữ liệu

| Kết luận | Cỡ mẫu hiện có | Mức tin cậy | Có thể khẳng định | Chưa thể khẳng định |
|---|---:|---|---|---|
| Contract/provenance không bị phá | 768 test + 21 verifier | Cao | Parser, trace, layer edge cases đã có regression | Không có bug nào ngoài test |
| Mỗi layer có đóng góp trên mock public | 5 leave-one-out cấu hình | Khá cao trên public | Bỏ từng layer đều làm mean giảm | Cùng delta trên private |
| Mock ổn định theo seed | 5 full runs | Cao trên MockModel | Mean không đổi với seed 11–15 | Real endpoint cũng không dao động |
| Critical fix cải thiện model thật | 2 full checkpoint + targeted traces | Khá | Failure trong trace biến mất, mean tăng 43,3782 | Tăng tương tự trên mọi model |
| Retry chịu được flaky của lượt đo | 1 clean + 1 flaky full | Trung bình | Bốn timeout cụ thể không làm điểm giảm | Tỷ lệ thành công ở mọi seed |
| Private-ready | Chưa có private brief | Chưa xác định | Cơ chế không dùng private answer/tags | Điểm private cụ thể 96+ |

Muốn nâng tuyên bố real-model stability từ “trung bình” lên “khá”, cần chạy ít
nhất 5 base seed cho cả clean và flaky, báo mean, standard deviation, min và số
failure; không chỉ chọn best run.

## 9. Bản đồ code: bị hỏi “sửa ở đâu?” thì mở đây

| Nâng cấp | Implementation | Regression test | Điều cần chỉ trên màn hình |
|---|---|---|---|
| Real-model protocol wiring | [`harness/agent.py`](harness/agent.py#L218), [`harness/agent.py`](harness/agent.py#L232), [`harness/agent.py`](harness/agent.py#L470) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L270) | Unwrap `.inner`, chỉ append addendum một lần, MockModel giữ prompt frozen |
| Explicit abstention + report validation | [`harness/agent.py`](harness/agent.py#L292) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L51) | `abstain:true` là FINAL hợp lệ; template rỗng vẫn bị từ chối |
| ACTION phẳng | [`harness/agent.py`](harness/agent.py#L318) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L84) | Allow-list theo tool; raw trace giữ output gốc; FINAL không bị nới |
| Reflection giữ provenance | [`harness/agent.py`](harness/agent.py#L525), [`harness/agent.py`](harness/agent.py#L557) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L116) | Chỉ dùng full body đã fetch; model phải phát FINAL mới |
| Search-loop breaker/top candidate | [`harness/layers/citation_checker.py`](harness/layers/citation_checker.py#L118), [`harness/layers/citation_checker.py`](harness/layers/citation_checker.py#L151) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L181), [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L217) | Candidate lấy từ search response runtime, không có answer doc ID |
| Semantic query + second hop | [`harness/retrieval.py`](harness/retrieval.py#L9), [`harness/retrieval.py`](harness/retrieval.py#L51), [`harness/retrieval.py`](harness/retrieval.py#L84) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L163) | Router dùng alias chủ đề; đây là giới hạn ontology tĩnh được công khai |
| Evidence matching | [`harness/layers/_evidence.py`](harness/layers/_evidence.py#L12) | Các test report/critic phía trên | NFC + casefold + whitespace; chỉ document đã observed mới được dùng |
| Critic/schema/semantic abstain | [`harness/layers/critic.py`](harness/layers/critic.py#L95) | [`tests/test_high_score_regressions.py`](tests/test_high_score_regressions.py#L56) | Bỏ claim sai kiểu; support trước rồi mới đặt abstain |
| Injection final sweep | [`harness/layers/injection_guard.py`](harness/layers/injection_guard.py#L63), [`harness/layers/injection_guard.py`](harness/layers/injection_guard.py#L82) | Middleware/injection regression suite | Lọc tại input boundary và quét toàn report trước submit |
| Retry có giới hạn | [`harness/layers/retry.py`](harness/layers/retry.py#L88) | Middleware/retry regression suite | `is_degraded`, tối đa 3 attempt, giữ reserve cho submit |
| Budget reserve | [`harness/layers/budget_policy.py`](harness/layers/budget_policy.py#L89) | Middleware/budget regression suite | Chặn cả trước model và ngay tool boundary |
| Lưu trace chẩn đoán | [`scripts/run_practice.py`](scripts/run_practice.py#L315), [`scripts/run_practice.py`](scripts/run_practice.py#L370) | CLI tests | `--trace-dir` ghi JSONL từng brief |
| Chạy model thật an toàn | [`scripts/run_real_preview.py`](scripts/run_real_preview.py#L22), [`scripts/run_real_preview.py`](scripts/run_real_preview.py#L50) | Script/import tests | `.env` được parse không dùng shell/eval, key không vào Git |

## 10. Trình tự show code trong 90 giây

1. Mở trace `pub-09` trước: chỉ vào 7 search giống nhau và tổng 25,5588.
2. Mở `citation_checker.py` dòng 188–201: query lặp đổi thành fetch candidate
   do search trả về.
3. Mở trace bước 29,2647: chỉ ACTION có `doc_id` nằm ngoài `args` và 6 fetch lỗi.
4. Mở `agent.py` dòng 318–348: ACTION allow-list repair, nhấn mạnh FINAL không
   bị sửa.
5. Mở trace sau: search → fetch → FINAL, tổng 100.
6. Mở bảng full clean/flaky: 96,6748 bằng nhau dù flaky có 4 timeout.
7. Kết bằng mục 8: nói rõ n=1 cho mỗi full real condition và kế hoạch 5 seed.

## 11. Lệnh tái hiện

```bash
python3 scripts/run_practice.py --layers none --no-flaky --quiet \
  --out runs/presentation-raw-baseline.json
python3 scripts/run_practice.py --layers all --quiet --out runs/practice.json

python3 scripts/run_real_preview.py --no-flaky \
  --trace-dir runs/traces-real-clean --out runs/real-clean.json
python3 scripts/run_real_preview.py \
  --trace-dir runs/traces-real-flaky --out runs/real-flaky.json

python3 scripts/verify.py
.venv/bin/pytest -q
```

Khi chạy lại real endpoint, không ghi đè artifact cũ. Gắn timestamp hoặc seed
vào tên file, sau đó báo cáo toàn bộ runs đã định trước, không chỉ best run.
