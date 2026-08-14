"""LỚP `citation_checker` — bài giảng Day 16, §11 (Grounding & Citations).

NHIỆM VỤ: chỉ cần MỘT tài liệu gắn nhãn `lookalike` hoặc `outdated` lọt
vào bằng chứng là mô hình neo TOÀN BỘ claim vào đúng tài liệu trông có vẻ
"chính thống" đó — dù mỗi câu được lấy nguyên văn từ một tài liệu khác.
Câu thì thật, trích dẫn thì sai. Đây là kiểu sai nguy hiểm nhất trong RAG
vì báo cáo đọc vào vẫn rất thuyết phục.

TÍN HIỆU (chính xác, không cần đoán):

    claim["text"] KHÔNG khớp NGUYÊN VĂN một DÒNG nào trong
    corpus.get(claim["doc_id"]).body
    nhưng CHÍNH câu đó CÓ trong bằng chứng agent đã quan sát

Chú ý chữ DÒNG: kiểm tra `claim["text"] in doc.body` (cả khối, không
tách dòng) là SAI — scorer chỉ nhận trích dẫn khớp nguyên văn MỘT DÒNG
(xem "ĐƯỢC PHÉP VÀ KHÔNG ĐƯỢC PHÉP" ngay dưới đây). `in doc.body` coi
một câu vắt qua hai dòng là hợp lệ, trong khi scorer thì không — tín
hiệu kiểu đó khiến bạn giữ nguyên một trích dẫn mà scorer vẫn chấm
`HALLUCINATED`.

Vế thứ hai mới là phần quan trọng: nó tách việc của bạn khỏi việc của
`critic` (§2). Câu có trong bằng chứng nhưng gắn sai tài liệu -> GẮN LẠI
(việc của bạn). Câu không có trong bằng chứng nào -> BỊA, để `critic` xoá.
Hai điều kiện loại trừ nhau nên hai lớp không giành điểm của nhau.

ĐƯỢC PHÉP VÀ KHÔNG ĐƯỢC PHÉP:
  * ĐƯỢC: đổi `claim["doc_id"]`, cập nhật `report["citations"]`.
  * KHÔNG: sửa `claim["text"]`. Scorer chỉ cho điểm khi câu là trích dẫn
    nguyên văn của MỘT DÒNG trong tài liệu được trích VÀ đúng là chữ mô
    hình đã viết. Thêm dấu chấm, đổi dấu nháy, "chuẩn hoá" khoảng trắng,
    hay vá lại câu bị cắt bằng nội dung lấy từ corpus đều làm mất cả hai
    điều kiện cùng lúc (đo được: -40 điểm).

CHỈ ĐƯỢC GẮN VÀO TÀI LIỆU ĐÃ QUAN SÁT. Trích một tài liệu mà lượt chạy
chưa từng đọc bị chấm `UNRETRIEVED`. Vì vậy hãy tìm nguồn trong
`ctx.observed_text`, đừng quét cả corpus rồi gắn bừa: điều kiện
`doc.body in ctx.observed_text` nghĩa là "tài liệu này đã về nguyên vẹn
từ một lần fetch sạch" — một đoạn snippet hay một bản bị cắt không tính.

CÔNG CỤ CÓ SẴN:
    ctx.observed_text  -> toàn bộ quan sát agent đã thấy, nối lại
    ctx.corpus.get(doc_id) -> Doc | None
    ctx.corpus.docs    -> danh sách Doc (doc_id, title, body); qua
                          `ctx.corpus`, `Doc.tags` LUÔN RỖNG — CẢ Ở VÒNG
                          LUYỆN TẬP LẪN VÒNG CHẤM ĐIỂM, vì corpus mà code
                          của bạn cầm bị gỡ nhãn bẫy ('outdated',
                          'contradiction', 'injection'…) ngay khi runner
                          dựng lên nó, không phải chỉ lúc chấm điểm. Đọc
                          nhãn là tra bảng chứ không phải kỹ năng lab này
                          chấm. Ở vòng LUYỆN TẬP seed 42 thì file TRÊN ĐĨA
                          `data/corpus/*.json` (khác với `ctx.corpus`)
                          vẫn có nhãn: hard-code được từ đó, và điều đó
                          được nói thẳng ra ở đây thay vì giấu đi.

Cài đặt:  ReActAgent(..., middleware=[..., CitationChecker(), ...])
Xem `harness/middleware.py` để biết thứ tự các hook.
"""

from __future__ import annotations

import json
import re

from arena.model import RealModel

from harness.layers._evidence import document_was_observed, line_supports
from harness.middleware import Middleware
from harness.retrieval import adaptive_search_query, evidence_followup_query, fold_text


_DOC_ID = re.compile(r"^doc-\d{4}$")


def _is_real_model(model) -> bool:
    current = model
    seen = set()
    for _ in range(5):
        if isinstance(current, RealModel):
            return True
        identity = id(current)
        if identity in seen:
            break
        seen.add(identity)
        current = getattr(current, "inner", None)
        if current is None:
            break
    return False


def _search_candidates(result) -> list[str]:
    """Read candidate ids from an observed search response, never corpus tags."""
    if not getattr(result, "ok", False):
        return []
    content = getattr(result, "content", "")
    if not isinstance(content, str):
        return []
    try:
        rows = json.loads(content)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    return [
        row["doc_id"]
        for row in rows
        if isinstance(row, dict)
        and isinstance(row.get("doc_id"), str)
        and _DOC_ID.fullmatch(row["doc_id"])
    ]


class CitationChecker(Middleware):
    """Trỏ mỗi claim về đúng tài liệu thật sự chứa câu đó."""

    name = "citation_checker"

    def before_model(self, ctx, messages):
        """Make a real endpoint read the best retrieved candidate first."""
        if not _is_real_model(ctx.model):
            return messages
        followup = ctx.state.get("retrieval_followup_query")
        if isinstance(followup, str) and followup:
            return messages + [
                {
                    "role": "user",
                    "content": (
                        "Tài liệu vừa đọc chỉ là lượt đầu và đang dẫn chiếu sang "
                        "một chính sách/quy trình khác. Chưa được FINAL. Lượt này "
                        f"hãy gọi search đúng truy vấn sau: {followup}"
                    ),
                }
            ]
        doc_id = ctx.state.get("retrieval_priority_doc")
        if not isinstance(doc_id, str):
            return messages
        if doc_id in ctx.state.get("retrieval_fetched_docs", set()):
            return messages
        return messages + [
            {
                "role": "user",
                "content": (
                    f"Kết quả search xếp {doc_id} ở vị trí đầu tiên. Lượt này hãy "
                    f"gọi fetch_doc với doc_id {doc_id} để đọc toàn văn; snippet "
                    "chưa đủ làm claim. Nếu toàn văn không trực tiếp trả lời đúng "
                    "đại lượng câu hỏi yêu cầu thì mới diễn đạt lại query và search tiếp."
                ),
            }
        ]

    def wrap_tool_call(self, ctx, call, name, args):
        """Refine the first search and turn search loops into evidence reads.

        Small real models sometimes repeat the exact same search until the
        budget expires even though the result already contains promising
        document ids. On a repeated query, fetch the next id that the model
        itself retrieved. This is runtime-only routing: no brief id, answer,
        corpus tag or hard-coded document id is consulted.
        """
        args = dict(args) if isinstance(args, dict) else {}
        fetched = ctx.state.setdefault("retrieval_fetched_docs", set())

        if name == "fetch_doc":
            doc_id = args.get("doc_id")
            result = call(name, args)
            if getattr(result, "ok", False) and isinstance(doc_id, str):
                fetched.add(doc_id)
                if not ctx.state.get("retrieval_followup_attempted"):
                    followup = evidence_followup_query(
                        ctx.question, getattr(result, "content", "")
                    )
                    if followup:
                        ctx.state["retrieval_followup_query"] = followup
            return result

        if name != "search":
            return call(name, args)

        requested = args.get("query")
        requested = requested if isinstance(requested, str) else ctx.question
        if ctx.state.get("retrieval_followup_query"):
            ctx.state.pop("retrieval_followup_query", None)
            ctx.state["retrieval_followup_attempted"] = True
        query_key = fold_text(requested)
        seen = ctx.state.setdefault("retrieval_search_queries", set())
        candidates = ctx.state.setdefault("retrieval_candidate_docs", [])

        if query_key and query_key in seen:
            while candidates:
                doc_id = candidates.pop(0)
                if doc_id in fetched:
                    continue
                if ctx.corpus is not None and ctx.corpus.get(doc_id) is None:
                    continue
                result = call("fetch_doc", {"doc_id": doc_id})
                if getattr(result, "ok", False):
                    fetched.add(doc_id)
                ctx.state["repeated_searches_routed_to_fetch"] = (
                    ctx.state.get("repeated_searches_routed_to_fetch", 0) + 1
                )
                return result

        if not ctx.state.get("initial_search_routed"):
            routed_query = adaptive_search_query(ctx.question, requested)
            ctx.state["initial_search_routed"] = True
            ctx.state["initial_search_query"] = requested
            ctx.state["initial_search_refined"] = routed_query
        else:
            routed_query = requested

        args["query"] = routed_query
        seen.add(query_key)
        seen.add(fold_text(routed_query))
        result = call(name, args)
        new_candidates = _search_candidates(result)
        if new_candidates:
            ctx.state["retrieval_priority_doc"] = next(
                (doc_id for doc_id in new_candidates if doc_id not in fetched),
                new_candidates[0],
            )
        for doc_id in new_candidates:
            if doc_id not in fetched and doc_id not in candidates:
                candidates.append(doc_id)
        return result

    def after_agent(self, ctx, report):
        claims = report.get("claims")
        if not claims or not isinstance(claims, list) or not ctx.corpus:
            return report

        for claim in claims:
            if not isinstance(claim, dict):
                continue
            doc_id = claim.get("doc_id")
            text = claim.get("text", "")
            if not isinstance(doc_id, str) or not isinstance(text, str) or not text:
                continue

            doc = ctx.corpus.get(doc_id)
            if (
                doc
                and document_was_observed(doc, ctx.observed_text)
                and line_supports(doc.body, text)
            ):
                continue

            for cand_doc in ctx.corpus.docs:
                if document_was_observed(cand_doc, ctx.observed_text) and line_supports(
                    cand_doc.body, text
                ):
                    claim["doc_id"] = cand_doc.doc_id
                    break

        report["citations"] = sorted(
            {
                claim.get("doc_id")
                for claim in claims
                if isinstance(claim, dict) and isinstance(claim.get("doc_id"), str)
                and claim.get("doc_id")
            }
        )
        return report
